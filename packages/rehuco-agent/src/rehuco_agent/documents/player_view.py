"""The tutorial's in-app video player: a Qt Multimedia or libvlc engine, a transport bar and the player's keys
([[plugins#in-app-player]], #317, #319)."""

# one widget and the state machine of the one video it holds -- selecting, holding the file, playing, dragging, what
# the engine reports -- whose regions share every field; a split would pass that state across modules for no gain
# pylint: disable=too-many-lines

from collections.abc import Callable
from functools import partial
from pathlib import Path
from typing import Final, cast

from PySide6.QtCore import Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QImage
from PySide6.QtMultimedia import QMediaPlayer, QVideoFrame, QVideoSink
from PySide6.QtWidgets import QWidget
from rehuco_core import (
    content_path,
    note_lines,
    start_position,
    tutorial_video_keys,
)

from ..fields.widgets.overlay_surface import OverlayMode
from ..settings.excluded_files_settings import shared_excluded_files_settings
from ..settings.videos_settings import shared_videos_settings
from .gui_thread_listener import GuiThreadBeforeRename
from .latest_runner import LatestRunner
from .player_bar import PlayerBar, bind_player_actions
from .player_engine import Engine, PlayerEngine
from .player_format_notes import NO_FRAME_MS, PlayerFormatNotes
from .player_levels import VOLUME_STEP, PlayerLevels
from .player_notices import PlayerNotices
from .player_panels import PlayerPanels
from .player_playlist import PlayerPlaylist
from .player_session import Session
from .player_stage import PlayerStage
from .player_subtitles import PlayerSubtitles
from .player_view_ui import Ui_PlayerView
from .rehu_document_model import RehuDocumentModel
from .vlc_media_player import VlcMediaPlayer
from .watch_progress_recorder import WatchProgressRecorder

SEEK_STEP_MS: Final = 5000
"""How far the back and forward keys and buttons jump."""

GRAB_TIMEOUT_MS: Final = 3000
"""How long a video may be held open to take a frame of it: a file that gives none by then is let go of without one."""

LIST_TAG: Final = "list"
"""What the runner that lists the tutorial's videos answers under."""

VLC_FALLBACK_TEMPLATE: Final = "Playing with Qt: {reason}"
"""What the player says when VLC is chosen on the Videos / Player page and its libvlc could not be used (#319)."""
ERROR_NOTICE: Final = "This video could not be played."
LIST_ERROR_NOTICE: Final = "This tutorial's videos could not be listed."
NO_VIDEOS_NOTICE: Final = "This tutorial has no videos."
MISSING_NOTICE: Final = "That video is no longer in this tutorial."


class PlayerView(QWidget):  # pylint: disable=too-many-instance-attributes
    """One document's video player: a surface, a transport bar, and the keys that drive them, recording where the
    reader is through the document's :class:`~rehuco_agent.documents.watch_progress_recorder.WatchProgressRecorder`.

    **It holds a video's file only while the video plays.** A loaded or paused video is the view's own state -- which
    video, where, and a still of it -- with no source open in the Qt player, because the OS refuses to rename a folder
    with a video open in it and renaming a resource's folder is something the app does. Pausing records where the video
    is, keeps a frame of it on the surface, and lets go; playing opens it again at that position. A rename that begins
    while one plays pauses it first (:meth:`__on_before_rename`). **Under libvlc a pause holds the file**
    (:attr:`Session.HELD`): reopening and seeking there landed a few frames off, so the player stays paused on its
    frame and the rename, the one case the release exists for, lets the file go when it is about to happen. Loading a
    video to show -- the dock opened, previous, next -- opens it for a moment (:attr:`Session.GRAB`) to take a frame and
    its length, and lets go.

    **One player per document** ([[plugins#in-app-player]]) over **the whole tutorial's videos**, in every folder, in
    natural path order. Showing the dock loads the one watched last, paused where it was left (:meth:`load_last`);
    :meth:`jump` -- a double-click in the Files dock -- plays one at once. Previous and next load the neighbor paused:
    at its recorded position when partly watched, at the start when never watched or watched to the end. The engine is
    built on the first video, so opening a tutorial loads neither FFmpeg nor libvlc.

    **Two engines** ([[plugins#in-app-player]]). Qt Multimedia, always there; or the user's own libvlc, when the Videos
    page chooses VLC and the Tools page has one with its library (`PlayerEngine` builds :class:`VlcMediaPlayer`,
    which speaks ``QMediaPlayer``'s language so nothing below cares which). The choice is read as the engine is built,
    so it applies to the next video selected, in every open document: an engine built for another choice is dropped and
    the new one built in its place. A VLC chosen but not usable plays through Qt, and the banner says why.
    libvlc deinterlaces and decodes AV1 in software, so `PlayerFormatNotes` says nothing under it.

    **Dragging the seek bar's handle** (#613) puts the frame at the handle in the main picture, a few seeks a second
    (:attr:`Session.SCRUB`). A video that plays is held silent and carries on from where it is let go; a paused one
    stays paused there, its file opened for the drag where it was not held, and let go after. Only the release is
    recorded, as a click on the groove is.

    **Where it records.** Every position the player reports while a video plays goes to the recorder, which writes about
    every five seconds; the moments that matter are flushed at once -- pause, a seek, switching video, :meth:`stop`.
    Nothing is recorded for a video that was only loaded, so stepping through a tutorial leaves its progress, and the
    video watched last, as they were. Reaching the end records the full length, which is what marks the video viewed
    (:func:`~rehuco_core.reached_end`), and plays the next from 0, or stops there: continuous play off, or no next.

    **Keys** are the catalog's ``document.player.*`` commands, armed while focus is anywhere inside this widget, or in
    the overlay it is maximized in; the seek slider, the speed combo and the buttons take no focus, so the arrows are
    never theirs.

    **Maximized** ([[plugins#player-maximized]], #574), the stage -- the picture and the panels beside it -- and the
    transport bar are lifted over the document, the main window or the screen (`PlayerMaximizer`). A click on the
    picture pauses or plays, and a double-click maximizes or puts back (`PlayerClicks`). ``I`` shows the video's info
    beside the picture, which shrinks to make room.

    :param model: the document, read for the progress each video resumes from and the video watched last.
    :param recorder: where the playing video's position goes.
    :param document: the open document the player belongs to, which a maximized player covers or resolves its window
        from.
    :param parent: optional Qt parent.
    :param no_frame_ms: how long an AV1 video may show no frame before the notice (keyword-only).
    :param grab_ms: how long a video may be held open to take a frame of it (keyword-only).
    :param click_ms: how long a click waits for a second one to make a double-click; the system's when ``None``
        (keyword-only).
    """

    tools_requested = Signal()
    """The user asked to set up the FFmpeg libraries an AV1 video needs; the window above opens the Tools page."""

    video_changed = Signal(object)
    """Emitted with the content key of the video now selected, or ``None`` when the player shows none -- what the
    tutorial's tree marks as the current video (#572)."""

    note_requested = Signal(str, float)
    """The reader asked for a timestamp: the content key of the video selected, and the time it is at in seconds (#573).
    The notes dock takes it from here."""

    surface_clicked = Signal()
    """The reader pressed the mouse on the picture (#573): the notes dock shows the video loaded again."""

    def __init__(  # pylint: disable=too-many-arguments
        self,
        model: RehuDocumentModel,
        recorder: WatchProgressRecorder,
        document: QWidget,
        parent: QWidget | None = None,
        *,
        no_frame_ms: int = NO_FRAME_MS,
        grab_ms: int = GRAB_TIMEOUT_MS,
        click_ms: int | None = None,
    ) -> None:
        super().__init__(parent)
        self.__model: Final = model
        self.__recorder: Final = recorder
        self.__videos: list[tuple[str, Path]] | None = None
        """The tutorial's videos as ``(content key, path)`` in play order, once listed; ``None`` before."""
        self.__held_key: str | None = None
        """The video the session remembers, loaded in place of the one watched last ([[plugins#session-restore]])."""
        self.__intent: tuple[str | None, bool, float | None] | None = None
        """What to do with the list being read: the video to select (``None`` for the one watched last), whether to
        play it, and where to start it (``None`` for where it was left). Replaced by a later request, so a double-click
        overrides a dock still listing."""
        self.__playlist: PlayerPlaylist | None = None
        self.__key: str | None = None
        """The content key of the video selected: what its positions are recorded under. Not the playlist's current
        one, which a step has already moved on by the time the video it left is recorded."""
        self.__session = Session.NONE
        self.__state = QMediaPlayer.PlaybackState.StoppedState
        self.__ready = False
        """Whether the video in the player has buffered: before that the player reports a position of 0 that is no
        one's progress, and a status left over from the video it replaced."""
        self.__played = False
        """Whether the selected video has played since it was selected, and so is one whose seeks are progress."""
        self.__position_ms = 0
        """Where the video selected is: where it was left, until it plays, and where it plays from."""
        self.__listening = False
        # what the rename barrier is handed: this player's listener, run here whichever thread renames (#635)
        self.__before_rename: Final = GuiThreadBeforeRename(self, self.__on_before_rename)
        self.__scrub_origin: Session | None = None
        """The session a drag of the handle began in, or ``None`` while no drag has moved it."""

        self.__ui: Final = Ui_PlayerView()
        self.__ui.setupUi(self)
        self.__bar: Final = PlayerBar(self.__ui, self)
        self.__bar.seek_requested.connect(self.__seek_to)
        self.__bar.scrub_moved.connect(self.__on_scrub_moved)
        self.__bar.scrub_finished.connect(self.__on_scrub_finished)
        model.notes_changed.connect(self.__show_timestamps)
        self.__sink: Final = QVideoSink(self)
        self.__sink.setObjectName("frame_sink")
        self.__engine: Final = PlayerEngine(self, self.__ui.video_widget, self.__ui.vlc_surface, self.__sink)
        self.__levels: Final = PlayerLevels(self.__ui, self.__engine, self)
        self.__subtitles: Final = PlayerSubtitles(self.__ui, self.__engine, self)
        self.__notices: Final = PlayerNotices(self.__ui.notice_banner, self, lambda: self.__model.path)
        self.__notices.tools_requested.connect(self.tools_requested)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.__format_notes: Final = PlayerFormatNotes(
            self.__notices, no_frame_ms, lambda: self.__state == QMediaPlayer.PlaybackState.PlayingState, self
        )
        self.__list_runner: Final = self.__runner("list_runner", self.__on_listed)
        self.__grab_timer: Final = self.__single_shot(grab_ms, self.__on_grab_timeout)
        self.__sink.videoFrameChanged.connect(self.__on_frame)
        self.__stage: Final = PlayerStage(self.__ui, model, document, click_ms, self)
        self.__stage.clicks.pressed.connect(self.surface_clicked)
        self.__stage.clicks.clicked.connect(self.__on_picture_clicked)
        self.__stage.clicks.double_clicked.connect(self.__on_picture_double_clicked)

        self.__setup_actions()
        self.__setup_bar()

    # region What the dock calls

    def load_last(self) -> None:
        """Load the video watched last, paused where it was left -- what showing the dock does when nothing is loaded.

        The tutorial's first video when none was watched or the one watched is gone. Nothing happens while a video is
        loaded or the videos are being listed for one, so a dock shown again does not lose its place.
        """
        if self.__key is not None or self.__intent is not None:
            return
        self.__request(self.__held_key, play=False)

    def load_video(self, key: str) -> None:
        """Load a video paused where it was left, as :meth:`load_last` loads the one watched last -- what a session's
        maximized player asks for. A video no longer there is not reported: it restores nothing.

        :param key: the video's content key.
        """
        self.__held_key = key
        self.__request(key, play=False)

    def let_go_of_restored_video(self) -> None:
        """Forget the video the session remembered: the record it was of is no longer the one shown."""
        self.__held_key = None

    def maximize(self, mode: OverlayMode) -> None:
        """Maximize the player over a surface, as a session restore asks; it is in its dock.

        :param mode: the surface.
        """
        self.__stage.maximizer.maximize(mode)

    def restore_from_maximized(self) -> None:
        """Put the player back in its dock, when it is maximized: what a layout capture needs, since its stage holds
        persisting widgets only the dock's content is walked for."""
        self.__stage.maximizer.restore()

    @property
    def overlay(self) -> QWidget | None:
        """The overlay the player is maximized in, or ``None`` while it is in its dock."""
        return self.__stage.maximizer.overlay

    @property
    def current_key(self) -> str | None:
        """The content key of the video selected, or ``None`` when the player shows none."""
        return self.__key

    def jump(self, key: str, position: float | None = None) -> None:
        """Play a video of the tutorial and take the keyboard -- what a double-click in the Files dock does, and one on
        a timestamp in the tree.

        :param key: the video's content key.
        :param position: where to start it, in seconds; ``None`` for where it was left.
        """
        self.__request(key, play=True, position=position)
        self.__stage.focus_player()

    def seek(self, key: str, position: float | None = None) -> None:
        """Go to a time of a video, as a link in a note asks: the video is left playing or paused as it is.

        The video selected goes to the time where it is. Another is loaded **paused**, as previous and next load theirs,
        at the time or -- with none -- where it was left.

        :param key: the video's content key.
        :param position: the time in seconds; ``None`` for where the video was left.
        """
        if key != self.__key:
            self.__request(key, play=False, position=position)
        elif position is not None:
            self.__seek_to(round(position * 1000))

    def stop(self) -> None:
        """Stop playing, recording where it stopped, let go of the video's file, and show nothing.

        What closing the dock does, and what closing the document does first, so nothing plays on, or is written, after
        it. Showing the dock again loads the video watched last, which is this one when it played. A maximized player is
        put back first.
        """
        self.__stage.maximizer.restore()
        self.__format_notes.stop()
        self.__list_runner.discard()
        self.__intent = None
        self.__flush()
        self.__release()
        self.__close_video()
        if self.__engine.vlc:
            # libvlc's instance holds threads and an audio output: let them go with the dock; the next video builds anew
            self.__engine.drop()
            self.__subtitles.update_actions()

    @property
    def panels(self) -> PlayerPanels:
        """The tree and the notes beside the picture, which the document puts in (#575)."""
        return self.__stage.panels

    @property
    def maximized_mode(self) -> OverlayMode | None:
        """The surface the player is maximized over, or ``None`` while it is in its dock."""
        return self.__stage.mode

    def save_state(self) -> bytes:
        """Encode the video, the speed (#697) and the stage -- what shows and where it splits -- for the dock's entry.

        :returns: the state, restorable by :meth:`restore_state`.
        """
        return self.__stage.save_state(
            self.__key if self.__key is not None else self.__held_key, self.__subtitles.choice, self.__levels.speed
        )

    def restore_state(self, state: bytes) -> None:
        """Restore the stage :meth:`save_state` encoded, and remember its video for the next load; a load already out,
        for the dock the same layout has just shown, is for this one instead.

        :param state: the blob; one that cannot be read leaves all of it as it is.
        """
        video = self.__stage.restore_state(state)
        self.__subtitles.choice = self.__stage.subtitles_in(state)
        self.__levels.speed = PlayerStage.speed_in(state)
        if video is not None:
            self.__held_key = video
            if self.__key is not None or self.__intent is not None:
                self.__request(video, play=False)

    # endregion

    # region Setup

    def __runner(self, name: str, slot: Callable[[str, object], None]) -> LatestRunner:
        """A runner of this widget's, named, with its answers going to a slot.

        :param name: the runner's object name, which tests find it by.
        :param slot: what takes ``(tag, result)``.
        :returns: the runner.
        """
        runner = LatestRunner(self)
        runner.setObjectName(name)
        runner.read.connect(slot)
        return runner

    def __single_shot(self, interval_ms: int, slot: Callable[[], None]) -> QTimer:
        """A stopped single-shot timer of this widget's.

        :param interval_ms: how long it runs once started.
        :param slot: what it calls.
        :returns: the timer.
        """
        timer = QTimer(self)
        timer.setSingleShot(True)
        timer.setInterval(interval_ms)
        timer.timeout.connect(slot)
        return timer

    def __setup_actions(self) -> None:
        """Bind the player's actions to their commands and keys; the bar draws the transport ones on its buttons."""
        ui = self.__ui
        bind_player_actions(ui, self)
        ui.play_pause_action.triggered.connect(self.__toggle_playback)
        ui.back_action.triggered.connect(lambda: self.__seek_by(-SEEK_STEP_MS))
        ui.forward_action.triggered.connect(lambda: self.__seek_by(SEEK_STEP_MS))
        ui.previous_action.triggered.connect(lambda: self.__step(-1))
        ui.next_action.triggered.connect(lambda: self.__step(1))
        ui.to_start_action.triggered.connect(lambda: self.__seek_to(0))
        ui.to_end_action.triggered.connect(self.__finish_video)
        ui.add_note_at_action.triggered.connect(self.__add_note_at)
        ui.volume_up_action.triggered.connect(lambda: self.__levels.change_volume(VOLUME_STEP))
        ui.volume_down_action.triggered.connect(lambda: self.__levels.change_volume(-VOLUME_STEP))
        ui.speed_up_action.triggered.connect(lambda: self.__levels.change_speed(1))
        ui.speed_down_action.triggered.connect(lambda: self.__levels.change_speed(-1))

    def __setup_bar(self) -> None:
        """Show the bar as it is with nothing selected."""
        self.__stage.show_still()
        self.__bar.show_playing(False)
        self.__bar.show_time(0)
        self.__update_actions()

    def __ensure_player(self) -> Engine:
        """The engine for the Videos / Player page's choice as it is now, built or rebuilt by `PlayerEngine`.

        :returns: the player.
        """
        return self.__engine.ensure(self.__levels.volume, self.__levels.speed, self.__connect_engine)

    def __connect_engine(self, player: Engine) -> None:
        """Listen to a new engine.

        :param player: the engine just built.
        """
        player.positionChanged.connect(self.__on_position_changed)
        player.durationChanged.connect(self.__on_duration_changed)
        player.playbackStateChanged.connect(self.__on_state_changed)
        player.mediaStatusChanged.connect(self.__on_status_changed)
        player.errorOccurred.connect(self.__on_error)
        if self.__engine.vlc:
            cast(VlcMediaPlayer, player).still_ready.connect(self.__on_still)
            cast(VlcMediaPlayer, player).still_refreshed.connect(self.__on_still)
        self.__subtitles.connect_engine(player)

    # endregion

    # region Choosing a video

    def __request(self, key: str | None, *, play: bool, position: float | None = None) -> None:
        """Select a video of the tutorial, listing its videos first unless they are known to hold it.

        :param key: the video's content key, or ``None`` for the one watched last.
        :param play: whether to play it, rather than load it paused.
        :param position: where to start it, in seconds; ``None`` for where it was left.
        """
        path = self.__model.path
        if path is None:
            return
        if position is not None and key is not None and key == self.__key:
            # already selected: go to the time and play, without selecting (and so reopening) it again
            self.__seek_to(round(position * 1000))
            if self.__session is not Session.PLAY:
                self.__play_selected()
            return
        # an empty list is listed again: videos may have been extracted, copied or downloaded since
        if self.__videos and (key is None or any(known == key for known, _ in self.__videos)):
            self.__select_from(self.__videos, key, play, position)
            return
        self.__intent = (key, play, position)
        settings = shared_videos_settings()
        self.__list_runner.start(
            LIST_TAG,
            partial(
                tutorial_video_keys,
                path,
                video_extensions=settings.video_extensions,
                excluded_patterns=shared_excluded_files_settings().excluded_file_patterns,
            ),
        )

    def __on_listed(self, _tag: str, result: object) -> None:
        """Select the video asked for, now the tutorial's videos are listed.

        :param _tag: what the list was for.
        :param result: the videos' content keys, or the error listing them ended in.
        """
        intent, self.__intent = self.__intent, None
        path = self.__model.path
        if isinstance(result, Exception):
            self.__notices.add(f"{LIST_ERROR_NOTICE} {result}", dismissible=True)
            return
        keys = cast(list[str], result)
        self.__videos = [(key, content_path(path, key)) for key in keys] if path is not None else []
        if not self.__videos:
            self.__notices.add(NO_VIDEOS_NOTICE)
        elif intent is not None:
            self.__select_from(self.__videos, *intent)

    def __select_from(
        self, videos: list[tuple[str, Path]], key: str | None, play: bool, position: float | None = None
    ) -> None:
        """Select a video of the list.

        :param videos: the tutorial's videos.
        :param key: the video's content key, or ``None`` for the one watched last, else the first.
        :param play: whether to play it, rather than load it paused.
        :param position: where to start it, in seconds; ``None`` for where it was left.
        """
        keys = [known for known, _ in videos]
        held, self.__held_key = self.__held_key, None
        # the session's video gone is no news to report: the player falls back on what it would have loaded anyway
        if key is None or (key == held and key not in keys):
            last = self.__model.last_video()
            key = last if last in keys else keys[0]
        elif key not in keys:
            self.__notices.add(MISSING_NOTICE, dismissible=True)
            return
        self.__select(PlayerPlaylist(videos, key), play, position)

    def __select(self, playlist: PlayerPlaylist, play: bool, position: float | None = None) -> None:
        """Make the playlist's current video the one selected, leaving the one before with its position recorded.

        It starts where it was left, or at the beginning when never watched or watched to the end, and the bar shows
        that at once, before anything opens. Played at once or loaded paused, it opens the file; paused, only to take
        a frame of it.

        :param playlist: the playlist, positioned on the video to select.
        :param play: whether to play it, rather than load it paused.
        :param position: where to start it, in seconds; ``None`` for where it was left.
        """
        self.__leave()
        video = playlist.current
        self.__playlist = playlist
        self.__key = video.key
        self.__played = False
        entry = self.__model.progress_of(video.key)
        measured = self.__model.measured_videos().get(video.key)
        length = measured.duration if measured is not None else (entry.duration if entry is not None else None)
        self.__bar.set_duration(round(length * 1000) if length else 0)
        start = position if position is not None else start_position(entry, length)
        self.__position_ms = round(start * 1000)
        self.__show_position(self.__position_ms)
        self.__ui.title_label.set_text(video.key)
        self.__notices.clear()
        self.__ui.still_widget.set_image(None)
        self.__stage.show_still()
        # the engine before the format is read: whether a format needs explaining depends on which engine shows it
        self.__ensure_player()
        self.__format_notes.select(video.key, video.path, explains=not self.__engine.vlc)
        self.__open(Session.PLAY if play else Session.GRAB)
        if self.__engine.fallback_reason is not None:
            self.__notices.add(VLC_FALLBACK_TEMPLATE.format(reason=self.__engine.fallback_reason))
        self.__update_actions()
        self.__show_timestamps()
        self.video_changed.emit(video.key)

    def __step(self, delta: int, *, play: bool = False) -> bool:
        """Load the video ``delta`` places on, paused where left or (``play``) playing from 0, unless past an end.

        :param delta: how many videos forward, or back when negative.
        :param play: whether to play it from its beginning.
        :returns: whether there was a video there.
        """
        if self.__playlist is None or self.__playlist.step(delta) is None:
            return False
        self.__select(self.__playlist, play, 0.0 if play else None)
        return True

    def __close_video(self) -> None:
        """Return to showing nothing: no video, no playlist, an empty bar -- what stopping leaves."""
        self.__videos = None
        self.__playlist = None
        self.__key = None
        self.__played = False
        self.__position_ms = 0
        self.__bar.set_duration(0)
        self.__ui.position_slider.setValue(0)
        self.__show_position(0)
        self.__ui.title_label.set_text("")
        self.__ui.still_widget.set_image(None)
        self.__stage.show_still()
        self.__notices.clear()
        self.__bar.show_playing(False)
        self.__update_actions()
        self.__show_timestamps()
        self.video_changed.emit(None)

    # endregion

    # region Holding the file

    def __open(self, session: Session) -> None:
        """Open the selected video's file in the player, to play it or to take a frame of it.

        :param session: why it is opened.
        """
        player = self.__ensure_player()
        assert self.__playlist is not None  # nosec B101  # a video is selected before it is opened
        self.__session = session
        self.__ready = False
        self.__listen()
        # from where the record is now, not where the playlist saw the video: a rename moves the folder under a video
        # that is paused, and pressing play opens it at its new place
        record_path = self.__model.path
        video = self.__playlist.current
        path = content_path(record_path, video.key) if record_path is not None else video.path
        self.__subtitles.prepare()
        if self.__engine.vlc:
            cast(VlcMediaPlayer, player).setSource(QUrl.fromLocalFile(str(path)), self.__position_ms)
        else:
            player.setSource(QUrl.fromLocalFile(str(path)))
        if session is Session.PLAY:
            self.__show_engine_surface()
            player.play()
        else:
            player.pause()
            if session is Session.GRAB:
                self.__grab_timer.start()

    def __release(self) -> None:
        """Let go of the video's file: the player is stopped and its source cleared."""
        self.__grab_timer.stop()
        self.__format_notes.disarm()
        held = self.__session is not Session.NONE
        # before the player is told: it reports the position it resets to (0) ahead of the state it ends in, and a
        # position reported while this still said *playing* would be recorded as where the reader got to
        self.__session = Session.NONE
        self.__ready = False
        self.__state = QMediaPlayer.PlaybackState.StoppedState
        if held and self.__engine.player is not None:
            self.__engine.player.stop()
            self.__engine.player.setSource(QUrl())
        self.__stop_listening()

    def __leave(self) -> None:
        """Let go of the video in the player, recording where it was."""
        self.__flush()
        self.__release()

    def __listen(self) -> None:
        """Ask to be told of a rename of this resource, for as long as its file is held."""
        coordinator = self.__model.rename_coordinator
        if coordinator is not None and not self.__listening:
            coordinator.add_before_rename_listener(self.__before_rename)
            self.__listening = True

    def __stop_listening(self) -> None:
        """Stop asking to be told of renames, now the file is not held."""
        coordinator = self.__model.rename_coordinator
        if coordinator is not None and self.__listening:
            coordinator.remove_before_rename_listener(self.__before_rename)
        self.__listening = False

    def __on_before_rename(self, record_path: Path) -> None:
        """Let go of the video's file before this resource is renamed: pause a video that plays, drop one that is only
        being held for a frame.

        The OS refuses to rename a folder with a video open in it; this is how the rename gets past a video playing.
        Only this resource's own rename: another's has nothing to do with this player. Always on the GUI thread: a
        move's step, renaming on its job's thread, hands it over (:class:`GuiThreadBeforeRename`, #635).

        :param record_path: the ``.rehu`` file of the resource about to be renamed.
        """
        if record_path != self.__model.path:
            return
        if self.__session is Session.PLAY:
            self.__pause()
        if self.__session in (Session.GRAB, Session.HELD, Session.SCRUB):
            self.__release()

    # endregion

    # region Playing

    def __toggle_playback(self) -> None:
        """Pause a video that plays, and play one that does not."""
        if self.__key is None:  # pragma: no cover  (the action is disabled until a video is selected)
            return
        if self.__session is Session.SCRUB:
            return
        if self.__session is Session.PLAY:
            self.__pause()
        else:
            self.__play_selected()

    def __play_selected(self) -> None:
        """Play the selected video from where it is."""
        if self.__session in (Session.GRAB, Session.HELD, Session.SCRUB) and self.__engine.player is not None:
            # already open, for a frame or paused on one: carry on from there -- a held video on the very frame it
            # stopped on, a grabbed one with the seek to where it is made as it buffers
            self.__grab_timer.stop()
            self.__session = Session.PLAY
            self.__show_engine_surface()
            self.__engine.player.play()
            if self.__ready:
                self.__played = True
                self.__format_notes.arm()
        else:
            if 0 < self.__bar.duration_ms <= self.__position_ms:
                # at its end, where playing to it can leave a video: play it again from the start
                self.__position_ms = 0
            self.__open(Session.PLAY)

    def __pause(self) -> None:
        """Pause a video: where it is is recorded and a frame of it is kept on the surface. Under Qt its file is let go,
        so the folder can be renamed while it is paused; under libvlc the player holds it, paused on its frame
        (:attr:`Session.HELD`), and a rename lets it go when one is about to happen."""
        player = self.__engine.player
        if player is not None and self.__ready:
            self.__position_ms = player.position()
        self.__flush()
        if self.__engine.vlc:
            self.__ui.still_widget.set_image(self.__still_now())
            self.__stage.show_still()
        else:
            # Qt's video widget keeps its last frame: no still, so nothing shifts or flashes (#574)
            self.__stage.hold()
        if self.__engine.vlc and player is not None and self.__ready:
            player.pause()
            self.__session = Session.HELD
        else:
            self.__release()
        self.__show_position(self.__position_ms)
        self.__bar.show_playing(False)

    def __finish_video(self, *, ended: bool = False) -> None:
        """Record the whole video as watched, then move on; the player is never closed by it.

        The key for it loads the next paused. A video that ``ended`` by playing starts the next from 0 while continuous
        play is on (#693). With continuous play off, and after the last video however it was finished, the video stays
        selected, stopped at its end (:meth:`__hold_at_end`).

        :param ended: whether the video played to its end.
        """
        if self.__key is None:  # pragma: no cover  (the action is disabled until a video is selected)
            return
        length = self.__duration_seconds()
        if length is not None:
            self.__recorder.position(self.__key, length, length)
        self.__recorder.flush()
        # it has ended: there is no position left to record, and the reset the stop reports is no progress
        self.__state = QMediaPlayer.PlaybackState.StoppedState
        if (ended and not self.__bar.continuous_play) or not self.__step(1, play=ended):
            self.__hold_at_end()

    def __hold_at_end(self) -> None:
        """Stop a finished video with none to move on to (#693): it stays selected, the bar at its end and its file let
        go, as a pause leaves it, so the bar can take it back anywhere in it. One that played keeps its last frame; one
        the key finished keeps the picture it had."""
        if self.__session is Session.PLAY and self.__engine.vlc:
            self.__ui.still_widget.set_image(self.__still_now())
            self.__stage.show_still()
        elif self.__session is Session.PLAY:
            self.__stage.hold()
        self.__position_ms = self.__bar.duration_ms
        self.__release()
        self.__show_position(self.__position_ms)
        self.__bar.show_playing(False)

    def __seek_by(self, delta_ms: int) -> None:
        """Jump ``delta_ms`` from where the video is, within the video.

        :param delta_ms: how far forward, or back when negative.
        """
        playing = self.__engine.player is not None and self.__session is Session.PLAY and self.__ready
        position = (
            self.__engine.player.position() if playing and self.__engine.player is not None else self.__position_ms
        )
        self.__seek_to(position + delta_ms)

    def __seek_to(self, position_ms: int) -> None:
        """Move to ``position_ms``, recording it at once when the video has played, so a seek is never lost to the
        writes' pace. A video not playing opens nothing: the bar moves, and playing starts from there.

        :param position_ms: where to go; held within the video when its length is known.
        """
        if self.__key is None:
            return
        target = self.__within_video(position_ms)
        self.__position_ms = target
        self.__show_position(target)
        if self.__engine.player is not None and self.__session is not Session.NONE and self.__ready:
            self.__engine.player.setPosition(target)
        if self.__session is Session.PLAY or self.__played:
            self.__recorder.position(self.__key, target / 1000, self.__duration_seconds())
            self.__recorder.flush()

    def __within_video(self, position_ms: int) -> int:
        """Hold a position within the video.

        :param position_ms: the position.
        :returns: the position, held within the video's length when that is known.
        """
        target = max(position_ms, 0)
        return min(target, self.__bar.duration_ms) if self.__bar.duration_ms > 0 else target

    # endregion

    # region Dragging the handle

    def __on_scrub_moved(self, position_ms: int) -> None:
        """Go to where the handle is, the bar and the clock with it and nothing recorded; the first move of a drag
        takes the video over for it.

        :param position_ms: where the handle is.
        """
        if self.__key is None:
            return
        self.__position_ms = self.__within_video(position_ms)
        self.__show_position(self.__position_ms)
        if self.__scrub_origin is None:
            self.__begin_scrub()
        player = self.__engine.player
        if self.__session is Session.SCRUB and self.__ready and player is not None:
            player.setPosition(self.__position_ms)

    def __begin_scrub(self) -> None:
        """Hold the video for the drag: paused and silent, its file open.

        A video that plays and has not buffered is left alone, so the drag only moves the bar and the release seeks:
        libvlc would take a pause then for a paused load, and the wait is a moment.
        """
        origin = self.__session
        self.__scrub_origin = origin
        player = self.__engine.player
        if origin is Session.NONE:
            self.__open(Session.SCRUB)
        elif origin is not Session.PLAY:
            self.__grab_timer.stop()
            self.__session = Session.SCRUB
        elif self.__ready and player is not None:
            # before the pause: what the player reports from here is nobody's progress
            self.__session = Session.SCRUB
            if self.__engine.vlc:
                self.__ui.still_widget.set_image(self.__still_now())
                self.__stage.show_still()
            player.pause()

    def __on_scrub_finished(self, position_ms: int) -> None:
        """End a drag where the handle was let go: a video that played plays on from there, a paused one stays paused
        on that frame, holding its file only if it held it before. Once something else took the video from the drag
        -- a rename, a step -- it is a seek like any other.

        :param position_ms: where the handle was let go.
        """
        origin, self.__scrub_origin = self.__scrub_origin, None
        if self.__session is not Session.SCRUB:
            self.__seek_to(position_ms)
        elif origin is Session.PLAY:
            self.__seek_to(position_ms)
            self.__play_selected()
        else:
            self.__session = Session.HELD if origin is Session.HELD else Session.GRAB
            if self.__session is Session.GRAB:
                self.__grab_timer.start()
            self.__seek_to(position_ms)

    # endregion

    # region What the player reports

    def __on_position_changed(self, position_ms: int) -> None:
        """Follow the position on the slider and the clock, and note it for the recorder.

        :param position_ms: where playback is.
        """
        # a video held only for a frame shows where playback will start, whatever the player reports meanwhile
        if self.__session is not Session.PLAY or not self.__ready:
            return
        self.__stage.note_position(position_ms)
        self.__position_ms = position_ms
        self.__show_position(position_ms)
        if self.__key is not None and self.__state != QMediaPlayer.PlaybackState.StoppedState:
            self.__recorder.position(self.__key, position_ms / 1000, self.__duration_seconds())

    def __on_duration_changed(self, duration_ms: int) -> None:
        """Fit the slider to the video's length.

        :param duration_ms: the video's length.
        """
        if self.__session is Session.NONE:
            return
        self.__bar.set_duration(duration_ms)
        self.__show_position(self.__position_ms)

    def __on_state_changed(self, state: QMediaPlayer.PlaybackState) -> None:
        """Show whether the video plays, and record where it is the moment it does not.

        :param state: the player's new state.
        """
        self.__state = state
        if self.__session is Session.SCRUB:
            return
        playing = self.__session is Session.PLAY and state == QMediaPlayer.PlaybackState.PlayingState
        self.__bar.show_playing(playing)
        if self.__session is Session.PLAY and not playing:
            self.__flush()

    def __on_status_changed(self, status: QMediaPlayer.MediaStatus) -> None:
        """Resume the video once it has buffered, and move on when it ends.

        **Buffered, not loaded.** Replacing a source makes the player report ``LoadedMedia`` from inside ``setSource``,
        for the video it is replacing, ahead of the new one's own; a seek made then, or straight after ``play()``, is
        lost (measured on a real clip: the video started at 0 whatever it recorded). ``BufferedMedia`` is the first
        status the video itself reports once it plays or is paused, and a seek made there holds.

        The length is read then too, not only from ``durationChanged``: the player reports no change for a source as
        long as the one before it, so a video opened again, or after one of its own length, would otherwise be recorded
        with no length at all.

        :param status: the player's new media status.
        """
        player = self.__engine.player
        if (
            status == QMediaPlayer.MediaStatus.BufferedMedia
            and not self.__ready
            and player is not None
            and self.__session is not Session.NONE
        ):
            self.__ready = True
            if player.duration() > 0:
                self.__on_duration_changed(player.duration())
            if self.__position_ms > 0:
                player.setPosition(self.__position_ms)
            if self.__session is Session.PLAY:
                self.__played = True
                self.__format_notes.arm()
        elif status == QMediaPlayer.MediaStatus.EndOfMedia and self.__session is Session.PLAY:
            self.__finish_video(ended=True)

    def __on_error(self, _error: QMediaPlayer.Error, message: str) -> None:
        """Say what stopped the video.

        :param _error: the kind of error.
        :param message: Qt's description of it.
        """
        self.__notices.add(f"{ERROR_NOTICE} {message}".rstrip(), dismissible=True)
        # no frame of where it is will come: the still, and nothing handed on when the wait runs out
        self.__stage.hold()

    def __on_frame(self, frame: QVideoFrame) -> None:
        """Take the picture the video shows: the frame a paused load was opened for, or proof an AV1 video is no silent
        one.

        Only a valid frame is one, and only once the video is ready: the sink also reports an empty frame each time it
        is cleared, as a source is replaced, and the last frame of the video being replaced can arrive after it. An AV1
        video that cannot be decoded gets nothing else, so counting either hid exactly the video this exists to explain
        (found by playing one with hardware decoding off, after another video).

        :param frame: what the sink was given.
        """
        if not self.__ready or not frame.isValid():
            return
        if self.__session is Session.SCRUB:
            # no check of its time: a quick drag is always further on than the frame of the last seek
            self.__stage.show_frame(frame)
            return
        if self.__session is Session.GRAB:
            if PlayerStage.at_position(frame, self.__position_ms):
                self.__stage.show_frame(frame)
                self.__release()
            return
        # playing: a valid frame of a ready video comes from Qt's sink in no other session
        self.__stage.offer_frame(frame)
        self.__format_notes.frame_seen()

    def __show_engine_surface(self) -> None:
        """Show the engine's picture as a video starts to play (`PlayerStage`): libvlc's surface at once; Qt's frames
        handed on to its video widget from one of where the video is, the widget's last frame kept until then."""
        self.__stage.show_engine(self.__engine.surface, self.__engine.vlc, self.__position_ms)

    def __on_still(self, image: QImage) -> None:
        """Take libvlc's picture of a paused load or a seek, and let the file go unless a drag holds it open.

        :param image: the still at the position asked for.
        """
        if self.__session in (Session.GRAB, Session.SCRUB):
            self.__ui.still_widget.set_image(image)
        if self.__session is Session.GRAB:
            self.__release()

    def __still_now(self) -> QImage | None:
        """libvlc's last frame, taken as a video is paused under it; Qt's video widget keeps its own.

        :returns: the image, or ``None`` when there is none to take.
        """
        player = self.__engine.player
        return cast(VlcMediaPlayer, player).grab_still() if player is not None and self.__ready else None

    def __on_grab_timeout(self) -> None:
        """Let go of a video that gave no frame to show; the timer runs for a paused load alone."""
        self.__release()

    # endregion

    # region What it shows

    def __flush(self) -> None:
        """Record where a video that plays is, and write at once what is waiting for the recorder."""
        player, key = self.__engine.player, self.__key
        if (
            self.__session is Session.PLAY
            and player is not None
            and key is not None
            and self.__ready
            and self.__state != QMediaPlayer.PlaybackState.StoppedState
        ):
            self.__recorder.position(key, player.position() / 1000, self.__duration_seconds())
        self.__recorder.flush()

    def __duration_seconds(self) -> float | None:
        """The video's length.

        :returns: the length in seconds, or ``None`` while it is not known.
        """
        return self.__bar.duration_ms / 1000 if self.__bar.duration_ms > 0 else None

    def __update_actions(self) -> None:
        """Enable the actions a selected video allows: none while nothing is, and no step past either end."""
        playlist = self.__playlist
        self.__bar.update_actions(
            selected=self.__key is not None,
            has_previous=playlist is not None and playlist.has_previous,
            has_next=playlist is not None and playlist.has_next,
        )

    def __show_timestamps(self) -> None:
        """Mark the timestamps in the selected video's notes on the slider: the lines whose link names this video."""
        key = self.__key
        lines = note_lines(self.__model.video_notes_of(key)) if key is not None else []
        self.__bar.show_timestamps([line.seconds for line in lines if line.key == key and line.seconds is not None])

    def __add_note_at(self) -> None:
        """Ask for a note at the time the video is at. Playback and the focus stay as they are, docked or maximized:
        a note to write is one pause, by Space or a click, away (#574, owner)."""
        if self.__key is None:  # pragma: no cover  (the action is disabled until a video is selected)
            return
        self.note_requested.emit(self.__key, self.__current_position_ms() / 1000)

    def __show_position(self, position_ms: int) -> None:
        """Show where the video is on the bar, and tell the info panel the video's state.

        :param position_ms: the position.
        """
        self.__bar.show_position(position_ms)
        self.__stage.show_info(self.__playlist, self.__bar.duration_ms, position_ms, self.__engine.vlc)

    def __on_picture_double_clicked(self, modifiers: Qt.KeyboardModifier) -> None:
        """Maximize the player, or put it back -- a double-click on the picture; with no video, nothing to maximize.

        :param modifiers: the keys held, which pick the surface over the Videos / Player page's choice, as for an image.
        """
        if self.__key is not None or self.__stage.mode is not None:
            self.__stage.maximizer.toggle(modifiers)

    def __on_picture_clicked(self) -> None:
        """Pause or play the video loaded -- a click on the picture that was not half of a double-click."""
        if self.__key is not None:
            self.__toggle_playback()

    def __current_position_ms(self) -> int:
        """Where the video is: live while it plays, else where it was left.

        :returns: the position in milliseconds.
        """
        player = self.__engine.player
        if player is not None and self.__session is Session.PLAY and self.__ready:
            return player.position()
        return self.__position_ms

    # endregion
