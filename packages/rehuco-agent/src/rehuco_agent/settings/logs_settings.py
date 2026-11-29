"""How much of the log each surface keeps ([[appendices.logging#configured-limits]], #200)."""

from functools import lru_cache
from typing import Final, cast

from borco_pyside.core import SimpleProperty
from borco_pyside.logging import DEFAULT_LOG_LIMIT
from borco_pyside.widgets import DEFAULT_MAX_LINES
from PySide6.QtCore import QObject, QSettings

from .persistent_settings import persistent_settings

GROUP: Final = "logs"
APP_LIMIT_KEY: Final = "app_limit"
RESOURCE_LIMIT_KEY: Final = "resource_limit"
FILE_SIZE_MB_KEY: Final = "file_size_mb"
FILE_BACKUPS_KEY: Final = "file_backups"
BANNER_LINES_KEY: Final = "banner_lines"

MINIMUM_APP_LIMIT: Final = 1
"""The smallest the app-wide limit can be set to -- one record, which is what the models themselves
clamp to.

Not zero: a surface holding nothing would look exactly like a surface nothing had been logged to, and
turning a log off is what closing its dock is for."""

MINIMUM_RESOURCE_LIMIT: Final = 0
"""The smallest the per-resource limit can be set to -- zero, meaning *keep everything* (#236).

Zero is free to mean that here because :data:`MINIMUM_APP_LIMIT` already rules out the reading it would
otherwise collide with: no surface can be asked to hold nothing, so a number that cannot mean *"keep
none"* is available to mean *"keep all"* instead. The library is told in its own terms
(:attr:`~borco_pyside.logging.LogModel.limit` is ``None``); this is the spelling a spin box can offer."""

MINIMUM_FILE_SIZE_MB: Final = 1
MAXIMUM_FILE_SIZE_MB: Final = 100
DEFAULT_FILE_SIZE_MB: Final = 1
"""The run log file's own size, in MB, before it rotates (#362) -- deliberately much smaller than the
in-app surfaces' record counts above: a run that never opens a document still fills it with the
startup banner, the singleton check and whatever a crash's traceback added, and a reader after a
crash wants the file that holds it, not a thousand-record buffer of records nobody asked to keep."""

MINIMUM_FILE_BACKUPS: Final = 1
MAXIMUM_FILE_BACKUPS: Final = 10
DEFAULT_FILE_BACKUPS: Final = 2
"""How many rotated run log files are kept alongside the live one (#362). Never zero: stdlib's own
`~logging.handlers.RotatingFileHandler` does not rotate at all with a backup count of zero, so "none"
is not a size to shrink to -- turning file logging off entirely isn't offered here, the way an app-wide
in-app limit can't be either."""

MINIMUM_BANNER_LINES: Final = 1
"""A banner always shows a line of its text."""

MAXIMUM_BANNER_LINES: Final = 20
"""A banner never takes the window, whatever the setting says."""

DEFAULT_BANNER_LINES: Final = DEFAULT_MAX_LINES
"""How many lines of its text a notice banner shows before *... and N more lines* (#709): the rest is read in the
log, where every banner's record is, a double-click away. Counts text lines only -- the *more lines* line and a live
countdown come on top."""

BYTES_PER_MB: Final = 1_000_000
"""Decimal MB, matching the units `humanize.naturalsize` reports the file's own usage in."""


class LogsSettings(QObject):
    """How many records the app-wide log surface and each resource's own keep
    ([[appendices.logging#configured-limits]]), the run log file's size, and how many lines a notice banner shows
    before the rest is read in the log (#709).

    A reactive ``QObject``, following `ImageViewerSettings` rather than the plain dataclass most of this
    app's settings use: a limit lowered in the settings dialog has to reach the surfaces **already
    open**, scrolled back, mid-job -- that is the whole point of [[appendices.logging#buffers]]'s
    "settable while running", and a value read only at construction could not do it.

    **Two values, and only two.** :attr:`app_limit` is also what the bridge's cache is capped at rather
    than being a third setting: that cache exists to fill the app-wide surface on attach, so a larger one
    could never be shown and a smaller one would truncate the replay.

    **The value is shared; the buffers are not.** :attr:`resource_limit` is one number applied to every
    resource surface. Changing it re-caps all of them, and changes nothing about what each holds relative
    to the others, or about clearing them.

    :param parent: optional Qt parent.
    """

    app_limit = SimpleProperty(DEFAULT_LOG_LIMIT)
    """How many records the app-wide log surface keeps -- and the cap on the bridge's replay cache."""

    resource_limit = SimpleProperty(DEFAULT_LOG_LIMIT)
    """How many records each resource's own log surface keeps, as stored -- or
    :data:`MINIMUM_RESOURCE_LIMIT` for all of them.

    What a surface is actually given is :attr:`effective_resource_limit`."""

    file_size_mb = SimpleProperty(DEFAULT_FILE_SIZE_MB)
    """How large the run log file (#362, [[appendices.logging#run-log-file]]) grows before it rotates,
    in MB."""

    file_backups = SimpleProperty(DEFAULT_FILE_BACKUPS)
    """How many rotated run log files are kept alongside the live one."""

    banner_lines = SimpleProperty(DEFAULT_BANNER_LINES)
    """How many lines of its text a notice banner shows (#709). Every strip follows a change, which reaches the
    banners shown after it: one already on screen keeps the number it was shown with."""

    @property
    def effective_resource_limit(self) -> int | None:
        """What a resource surface is really capped at: :attr:`resource_limit`, but never above
        :attr:`app_limit` -- or ``None`` for no cap at all.

        The bridge's cache is also its queue ([[appendices.logging#buffers]]), so a resource surface
        asked to hold more than the bridge does can never fill past it -- the entries were dropped before
        they could arrive. Clamping keeps the number this page shows honest rather than leaving a
        promise the plumbing cannot keep.

        **The clamp does not apply to no cap.** Unbounded is not a larger number, so it is not *above*
        the app limit in the sense the clamp exists for -- there is no number to hold down. It is also
        the one setting the clamp's guarantee does not cover: a surface capped at or below
        :attr:`app_limit` always holds exactly what it says, since the entries the bridge dropped are
        ones it would have dropped itself, while an unbounded one would have kept them
        ([[appendices.logging#configured-limits]], #236).
        """
        if self.resource_limit == MINIMUM_RESOURCE_LIMIT:
            return None
        return min(self.resource_limit, self.app_limit)

    def load(self, settings: QSettings) -> None:
        """Replace the current limits with what's in persistent storage.

        A stored value below its own minimum -- an ``.ini`` edited by hand, or written by a version that
        allowed a negative -- is raised to it rather than refused: an unreadable preference must not stop
        a log surface from opening. The two minima differ, which is the whole of #236 at this layer: a
        stored zero is a floor for the resource limit and a mistake for the app one.

        :param settings: the ``QSettings`` to read from.
        """
        settings.beginGroup(GROUP)
        self.app_limit = max(MINIMUM_APP_LIMIT, cast(int, settings.value(APP_LIMIT_KEY, DEFAULT_LOG_LIMIT, type=int)))
        self.resource_limit = max(
            MINIMUM_RESOURCE_LIMIT, cast(int, settings.value(RESOURCE_LIMIT_KEY, DEFAULT_LOG_LIMIT, type=int))
        )
        self.file_size_mb = max(
            MINIMUM_FILE_SIZE_MB,
            min(
                MAXIMUM_FILE_SIZE_MB,
                cast(int, settings.value(FILE_SIZE_MB_KEY, DEFAULT_FILE_SIZE_MB, type=int)),
            ),
        )
        self.file_backups = max(
            MINIMUM_FILE_BACKUPS,
            min(
                MAXIMUM_FILE_BACKUPS,
                cast(int, settings.value(FILE_BACKUPS_KEY, DEFAULT_FILE_BACKUPS, type=int)),
            ),
        )
        self.banner_lines = max(
            MINIMUM_BANNER_LINES,
            min(
                MAXIMUM_BANNER_LINES,
                cast(int, settings.value(BANNER_LINES_KEY, DEFAULT_BANNER_LINES, type=int)),
            ),
        )
        settings.endGroup()

    def save(self, settings: QSettings) -> None:
        """Save the current limits to persistent storage.

        :param settings: the ``QSettings`` to write to.
        """
        settings.beginGroup(GROUP)
        settings.setValue(APP_LIMIT_KEY, self.app_limit)
        settings.setValue(RESOURCE_LIMIT_KEY, self.resource_limit)
        settings.setValue(FILE_SIZE_MB_KEY, self.file_size_mb)
        settings.setValue(FILE_BACKUPS_KEY, self.file_backups)
        settings.setValue(BANNER_LINES_KEY, self.banner_lines)
        settings.endGroup()


@lru_cache(maxsize=1)
def shared_logs_settings() -> LogsSettings:
    """The single, process-wide `LogsSettings` instance, loaded from persistent storage on first call.

    The same shape, and for the same reason, as
    :func:`~rehuco_agent.settings.image_viewer_settings.shared_image_viewer_settings`: every log surface
    and the bridge itself subscribe to *this* object, so a per-reader copy would leave the settings
    page's Save reaching nothing.

    :returns: the shared instance.
    """
    settings = LogsSettings()
    settings.load(persistent_settings())
    return settings
