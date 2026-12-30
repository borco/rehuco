"""QApplication wiring: single-instance guard, argv/QFileOpenEvent routing to the main window
([[nodes#single-instance]]).
"""

import hashlib
import logging
import os
import time
from pathlib import Path
from typing import Final, override

# force PySide6.Qt* imports to run before importing PySide6QtAds: see [[appendices.qt-ads#libxkbcommon-race]]
from PySide6.QtCore import QEvent  # isort: skip
from PySide6.QtGui import QColor, QFileOpenEvent, QFontDatabase, QGuiApplication, QIcon  # isort: skip
from PySide6.QtWidgets import QApplication  # isort: skip

import PySide6QtAds as QtAds
from borco_core import absolute_path
from borco_pyside.core import ApplicationSingleton
from borco_pyside.logging import setup_console_logging
from borco_pyside.theming import read_resource_bytes, recolored_svg_icon
from borco_pyside.widgets import (
    LineEditClearActionFilter,
    MessageBanner,
    MessageBannerSeverity,
    MessageBannerSeverityStyle,
)
from rehuco_core import prune_staged

from . import main_rc  # noqa: F401  # pylint: disable=unused-import  # registers :/icons/... resources
from .app_logging import shared_log_bridge
from .fields.colors import ERROR_COLOR, INFO_COLOR, WARNING_COLOR
from .main_window import MainWindow
from .playback_libraries import shared_playback_libraries
from .redaction_detector import follow_detector_setting
from .registration_linux import DESKTOP_FILE_NAME
from .run_log import shared_run_log
from .settings.persistent_settings import (
    STAGED_IMAGES_MAX_AGE,
    persistent_settings,
    settings_dir,
    staging_folder,
)

LOG: Final = logging.getLogger(__name__)

APP_ID: Final = "rehuco-agent"
"""Stable per-app identifier for :class:`ApplicationSingleton`'s local-server name."""

APPLICATION_DISPLAY_NAME: Final = "rehuco"
"""The app's name in window titles -- the main window's own title, and the suffix the platform adds to every
other top-level's, a floating dock's included."""

ICON_RESOURCE: Final = ":/icons/rehuco-agent.svg"
"""qrc path to the app icon, registered by importing :mod:`rehuco_agent.main_rc`."""

WARNING_BANNER_ICON_RESOURCE: Final = ":/icons/banner_warning.svg"
"""qrc path to the inline notice banner's ``warning`` severity icon (#94)."""

INFO_BANNER_ICON_RESOURCE: Final = ":/icons/banner_info.svg"
"""qrc path to the inline notice banner's ``info`` severity icon (#94)."""

ERROR_BANNER_ICON_RESOURCE: Final = ":/icons/banner_error.svg"
"""qrc path to the inline notice banner's ``error`` severity icon (#94)."""

ICON_FONT_RESOURCES: Final = (
    ":/fonts/Phosphor-Bold.ttf",
    ":/fonts/Phosphor-Fill.ttf",
)
"""qrc paths to the custom icon fonts loaded at startup: bold (every action/toggle/close-button glyph
in :mod:`rehuco_agent.glyphs`, including the ``close_glyph`` passed to each ``QtAdsFocusTracker``)
and fill (the rating field's filled stars). Thin, Light, and regular were each vendored for
experimentation but never ended up with a sole consumer once bold covered every glyph, so they're
pruned (#37). No
``Phosphor-Duotone.ttf`` -- Phosphor's duotone rendering isn't implemented in the font files at all,
only in their web/Flutter packages, so a glyph drawn from it can only ever be a flat, single-color
silhouette ([[appendices.theming_and_styling#duotone-font-limitation]])."""


SETTINGS_DIR_DIGEST_LENGTH: Final = 8
"""Hex digits of a settings dir's hash in :func:`instance_app_id` -- enough to tell a handful of folders apart."""


def instance_app_id() -> str:
    """The single-instance id of this run: :data:`APP_ID`, or one of its own for a settings dir (#494).

    A run with its own settings must not forward to one using another's -- a dev build launched beside the
    installed one would hand it its paths and quit. Two runs on the same folder still share one instance.
    """
    folder = settings_dir()
    if folder is None:
        return APP_ID
    digest = hashlib.sha1(os.path.normcase(folder).encode("utf-8"), usedforsecurity=False).hexdigest()
    return f"{APP_ID}-{digest[:SETTINGS_DIR_DIGEST_LENGTH]}"


def application_display_name() -> str:
    """:data:`APPLICATION_DISPLAY_NAME`, with a settings dir's name after it so the window says which state it
    runs on (#494)."""
    folder = settings_dir()
    return APPLICATION_DISPLAY_NAME if folder is None else f"{APPLICATION_DISPLAY_NAME} [{folder.name}]"


class Application(QApplication):
    """The single ``QApplication``, holding the one :class:`MainWindow` every path opens into.

    Handles both argv-based opens (Windows ProgID ``"%1"`` forwarding) and ``QFileOpenEvent``
    (macOS double-click delivery) -- see [[nodes#single-instance]]. The main window is deliberately
    **not** built here: a ``QApplication`` must exist before :class:`~borco_pyside.core.ApplicationSingleton`
    can even check whether this process is the primary instance, but building the
    ``QMainWindow``-based dock shell is real, visible work that a forwarding (non-primary) process
    should never do -- see :meth:`show_main_window`, called only once ``run()`` confirms primary.

    :param argv: process argv, forwarded to the ``QApplication`` base constructor.
    """

    def __init__(self, argv: list[str]) -> None:  # pragma: no cover
        # untestable: super().__init__(argv) constructs the real C++-backed QApplication, and
        # Qt permits only one per process -- packages/borco-pyside's tests already construct a
        # plain QApplication earlier in the same session, so a real Application can never be
        # constructed here; mocking away QApplication.__init__ instead risks a crash, since
        # setWindowIcon() below needs a genuinely-constructed object, not a skipped one
        super().__init__(argv)
        # the name the platform appends to top-level window titles ("Settings - rehuco" on a floated dock) and
        # the title QtAds gives a floating window holding several docks -- unset, both fall back to the
        # application name, which is argv[0] ("python"). Only the display name: the application name keys
        # QSettings' storage
        self.setApplicationDisplayName(application_display_name())
        self.setWindowIcon(QIcon(ICON_RESOURCE))
        for font_resource in ICON_FONT_RESOURCES:
            QFontDatabase.addApplicationFont(font_resource)
        clear_action_filter = LineEditClearActionFilter(self)
        self.installEventFilter(clear_action_filter)
        # give the inline notice banner (#94) this app's own icons/brand colors for every severity it
        # uses, rather than borco-pyside's generic fallback (MessageBanner.SEVERITY_STYLES's own
        # docstring covers the override seam this uses) -- a shared class-level table, not
        # per-instance, so every DocumentWidget (hence every locked document's banner) picks this up
        # automatically
        MessageBanner.SEVERITY_STYLES.update(
            {
                MessageBannerSeverity.WARNING: self.__severity_style(WARNING_BANNER_ICON_RESOURCE, WARNING_COLOR),
                MessageBannerSeverity.INFO: self.__severity_style(INFO_BANNER_ICON_RESOURCE, INFO_COLOR),
                MessageBannerSeverity.ERROR: self.__severity_style(ERROR_BANNER_ICON_RESOURCE, ERROR_COLOR),
            }
        )
        self.__main_window: MainWindow | None = None

    @staticmethod
    def __severity_style(icon_resource: str, color: str) -> MessageBannerSeverityStyle:  # pragma: no cover
        """Build one inline-notice-banner severity's style: its icon (recolored from ``icon_resource``)
        and the same ``color`` for the row's left-border accent.

        Reachable only from ``__init__`` (see its own untestability note) -- never called on its own.

        :param icon_resource: qrc path to the severity's source SVG icon.
        :param color: the accent color, for both the icon and the border.
        :returns: the built style.
        """
        return MessageBannerSeverityStyle(
            margin_color=color, icon=recolored_svg_icon(read_resource_bytes(icon_resource), QColor(color))
        )

    @override
    def event(self, event: QEvent) -> bool:
        if isinstance(event, QFileOpenEvent):  # macOS double-click/"Open With" delivery, not argv
            self.open_path(event.file())
            return True
        return super().event(event)  # pragma: no cover  (see __init__: no real instance to hit this on)

    def show_main_window(self) -> MainWindow:
        """Build the main window on first call, then bring it to the foreground every time.

        :returns: the single main window.
        """
        if self.__main_window is None:
            # must run before this process's first CDockManager, whichever window ends up
            # constructing it -- neither flag set below takes effect if set after. Set here
            # rather than in any one window's own __init__: show_main_window() is currently the
            # earliest point that builds a window at all, and the only one reached solely by the
            # primary instance -- if some other QtAds-based window is ever built before
            # MainWindow, move these calls ahead of that construction instead. The set replaces QtAds'
            # defaults rather than adding to them, so FloatingContainerHasWidgetTitle -- a floating window
            # holding one dock takes that dock's title, not the app's -- has to be listed too
            # ([[appendices.qt-ads#floating-titles]])
            config_flags = QtAds.CDockManager.eConfigFlag
            QtAds.CDockManager.setConfigFlags(
                config_flags.AllTabsHaveCloseButton
                | config_flags.DockAreaHasTabsMenuButton
                | config_flags.MiddleMouseButtonClosesTab
                | config_flags.FloatingContainerHasWidgetTitle
            )
            # pinning (#279), under the same before-the-first-manager rule. DefaultAutoHideConfig is
            # QtAds' own recommended set -- pinning enabled, a pin button on each dock area, a
            # minimize button on a slid-out dock, and collapse on a click outside it -- and nothing is added to
            # it. AutoHideShowOnMouseOver (hover to peek) is deliberately absent: its delay timer keeps a raw
            # pointer to the last hovered sidebar tab and fires into it after that tab is deleted, so unpinning a
            # dock under the mouse crashed the app (#492). AutoHideSideBarsIconOnly is deliberately absent too:
            # it drops each sidebar tab's title in favor of the dock's icon, and no dock here sets
            # one, so it would leave the sidebar saying nothing at all
            # ([[appendices.qt-ads#auto-hide-icon-only]]).
            auto_hide_flags = QtAds.CDockManager.eAutoHideFlag
            QtAds.CDockManager.setAutoHideConfigFlags(auto_hide_flags.DefaultAutoHideConfig)
            self.__main_window = MainWindow()
        self.__main_window.raise_and_activate()
        return self.__main_window

    def open_path(self, path: str) -> None:
        """Open ``path`` in the main window's document dock, bringing the window forward.

        :param path: filesystem path to a ``.rehu`` file, or to a directory-scoped resource's
            directory ([[data-model#resource-scoping]], e.g. from the "Open with Rehuco" folder/
            folder-background shell verbs, #43) -- see :meth:`MainWindow.open_path`.
        """
        self.show_main_window().open_path(path)


def leave_launch_directory() -> None:
    """Step out of the directory this process was started in, into the user's home (#355).

    Explorer starts the app *inside* the folder it was asked to open -- the folder-background verb
    and a double-clicked ``.rehu`` both do -- and a process's working directory is an open handle on
    that folder: NTFS refuses to rename it for as long as the process lives (WinError 32, measured),
    and no :class:`~rehuco_core.RenameCoordinator` yield reaches it. So an app meant to sit in the tray
    for a whole session would keep the first folder it was opened from locked all session. argv, the
    one relative input the app takes, is already resolved against the launch directory by the time
    this runs (#297), so nothing is lost by leaving it.

    A failure is logged and otherwise ignored: staying put costs a rename later, which then says so
    (#355), and is no reason not to start.
    """
    try:
        os.chdir(Path.home())
    except OSError, RuntimeError:
        # RuntimeError: Path.home() with no home directory to resolve
        LOG.warning("Could not leave the launch directory for the home directory", exc_info=True)


def run(argv: list[str]) -> int:
    """Claim the single-instance role (or forward to the existing one) and start the event loop.

    Sets the desktop file name before the ``QApplication`` exists, because that is what ties this
    process's windows to the ``.desktop`` entry `rehuco_agent.registration_linux` writes (#209):
    the Wayland ``app_id``, and ``StartupWMClass`` matching on X11. Without it the icon and the
    taskbar pin resolve to nothing in particular -- the Linux counterpart of the Windows AUMID set
    in ``__main__``. Deliberately unconditional rather than behind a ``sys.platform`` branch: Qt
    reads it on the X11/Wayland platform plugins only, so it is inert on Windows and macOS, and a
    branch would buy a coverage exclusion instead of behavior.

    :param argv: process argv (``sys.argv``); ``argv[1:]`` are ``.rehu``/directory paths to open
        immediately (see :meth:`Application.open_path`).
    :returns: process exit code; ``0`` immediately if this process forwarded to a running primary.
    """
    setup_console_logging()
    # before the first record worth keeping, and before there is any GUI: the bridge caches what it
    # receives and replays it to the log docks as they attach (#200, [[appendices.logging#replay]]), so
    # the settings path below, the singleton check, and a failure during startup are all still there to
    # be read once a dock is first opened. It must also come *after* setup_console_logging, which
    # basicConfig makes a no-op once any handler is on the root logger
    shared_log_bridge()
    # same reasoning, one layer further: everything above (and everything below, until this run's role
    # is known) belongs in the persistent run log too, not only the in-app surfaces (#362)
    run_log = shared_run_log()
    run_log.start(argv)
    exit_code: int | None = None
    try:
        QGuiApplication.setDesktopFileName(DESKTOP_FILE_NAME)
        LOG.info("Settings file: %s", Path(persistent_settings().fileName()))
        shared_playback_libraries().log_outcome()
        app = Application(argv)
        singleton = ApplicationSingleton(app)
        # resolved here, in the launching process, rather than left to whichever process ends up opening
        # them: a relative path is only ever meaningful against *this* process's cwd, and once forwarded
        # to a running primary it would resolve against that primary's cwd instead (#297)
        resolved_paths = [str(absolute_path(path)) for path in argv[1:]]
        leave_launch_directory()
        # ``resolved_paths`` is passed explicitly rather than left to setup()'s own ``sys.argv[1:]``
        # default: the two are the same in production (``run(sys.argv)``), but this function's contract
        # is that its *parameter* is the argv -- honored when primary (opened below), so also honored
        # when forwarding, rather than silently substituting the process's real command line
        if not singleton.setup(instance_app_id(), resolved_paths):
            # not primary: setup() already forwarded the resolved paths to the existing primary
            run_log.become_forwarder()
            exit_code = 0
            return exit_code
        run_log.become_primary()
        run_log.watch(app)
        # the primary alone: a second launch only forwards, and must not delete what the running one just staged
        prune_staged(staging_folder(), STAGED_IMAGES_MAX_AGE, time.time())
        # before the first window: the documents it opens ask for the steps as they show their images
        follow_detector_setting()

        def open_forwarded(paths: list[str]) -> None:
            """Bring this instance forward, then open whatever it was handed.

            **The raise is unconditional, and comes first.** Starting the app again while it is already
            running is a request to see it, whether or not the launch carried a path -- and with tray
            mode on (#205) the window it should come back to may be hidden, with only a tray icon left
            to say the app is there at all. ``paths`` is empty for exactly that launch (a plain
            double-click on the app itself), so the loop below is never what shows the window; without
            this call, such a launch would look like nothing happened.

            Also this process's own startup path, so the window is shown once, here, rather than by a
            separate call that the forwarded case would have to remember to repeat.

            :param paths: the launching process's arguments -- filesystem paths to open; empty for a
                bare relaunch.
            """
            app.show_main_window()
            for path in paths:
                app.open_path(path)

        # connected before the first call below, so a forward arriving during startup is never missed
        singleton.other_instance_run.connect(open_forwarded)
        open_forwarded(resolved_paths)  # this (primary) process's own paths, e.g. from Windows ProgID "%1"

        try:
            exit_code = app.exec()
        except Exception as error:
            run_log.log_exception(error, "app.exec()")
            raise
        return exit_code
    finally:
        run_log.finish(exit_code)
