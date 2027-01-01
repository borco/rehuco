"""Several images of a pack put on the clipboard together (#817), read and staged off the GUI thread: a whole pack on a
share takes minutes, and the app stays usable meanwhile.

Not the app-wide task queue, as an image download is not: it belongs to the grid it was asked in, and ends with it. A
daemon thread and not a pool's, since a share that stops answering must not hold up quitting
([[appendices.code-conventions#worker-threads]]).
"""

import logging
import threading
import time
from collections.abc import Sequence
from contextvars import copy_context
from typing import Final

from borco_pyside.widgets import MessageBannerSeverity
from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtGui import QAction, QGuiApplication

from ...fields.widgets.image_export import ClipboardTurn, ExportPlan, ImageExporter, StagedImages
from ...fields.widgets.image_source import ImageSource
from ...logged_banner import Notice
from ...pool_relay import PoolRelay

LOG: Final = logging.getLogger(__name__)

NOTICE_DELAY_MS: Final = 500
"""How long a copy runs before the document's banner says so: a short one is over before it could be read."""

PROGRESS_INTERVAL: Final = 0.1
"""How long the worker waits before it says again how far it is, in seconds."""

COPYING_MESSAGE: Final = "Copying {count} images…"
"""What the banner says while a copy runs -- and its record, once."""

COPYING_PROGRESS: Final = "{done} done"
"""The banner's live part."""

CANCEL_TEXT: Final = "Cancel"


class ImageCopies(QObject):
    """One grid's copies of several images at once. One runs at a time in the whole app, and whatever is copied after it
    takes its place (:class:`~rehuco_agent.fields.widgets.image_export.ClipboardTurn`).

    The clipboard is set once every file is staged, and keeps what it had until then, and for good when the copy is
    canceled.

    :param exporter: what stages the images.
    :param parent: the grid.
    """

    changed = Signal()
    """Fires when :attr:`notice` may have changed."""

    finished = Signal(object)
    """Fires with a copy's :class:`~rehuco_agent.fields.widgets.image_export.ExportReport` once it is over, unless it
    was canceled."""

    def __init__(self, exporter: ImageExporter, parent: QObject) -> None:
        super().__init__(parent)
        self.__exporter: Final = exporter
        self.__plan: ExportPlan | None = None
        """What is being copied; ``None`` while nothing is."""
        self.__indexes: tuple[int, ...] = ()
        """The images asked for, those left out included."""
        self.__done = 0
        self.__stop = threading.Event()
        """Ends the copy running now; each copy has its own."""
        self.__delay: Final = QTimer(self)
        self.__delay.setSingleShot(True)
        self.__delay.setInterval(NOTICE_DELAY_MS)
        self.__delay.timeout.connect(self.changed)
        ClipboardTurn.instance().taken.connect(self.cancel)
        self.__cancel_action: Final = QAction(CANCEL_TEXT, self)
        # queued, so the banner button that triggered it is not rebuilt away inside its own click
        self.__cancel_action.triggered.connect(self.cancel, Qt.ConnectionType.QueuedConnection)

    @property
    def notice(self) -> list[Notice]:
        """The document's banner for a copy that has run for a moment, with how far it is and a *Cancel*."""
        if self.__plan is None or self.__delay.isActive():
            return []
        return [
            Notice(
                MessageBannerSeverity.INFO,
                COPYING_MESSAGE.format(count=len(self.__plan.images)),
                self.__cancel_action,
                COPYING_PROGRESS.format(done=self.__done),
            )
        ]

    def copy(self, source: ImageSource, indexes: Sequence[int]) -> None:
        """Put images on the clipboard once they are staged, in place of a copy still running.

        :param source: the images.
        :param indexes: those to copy.
        """
        ClipboardTurn.instance().taken.emit()
        plan = self.__exporter.plan(source, indexes)
        self.__indexes = tuple(indexes)
        self.__plan, self.__done, self.__stop = plan, 0, threading.Event()
        self.__delay.start()
        # a thread inherits nothing of what its records are about
        run = copy_context().run
        threading.Thread(
            target=run, args=(self.__run, PoolRelay.instance(), plan, self.__stop), name="image-copies", daemon=True
        ).start()

    def cancel(self) -> None:
        """End the copy running now, if one is, leaving the clipboard as it is."""
        if self.__plan is None:
            return
        self.__end()
        self.changed.emit()

    def detach(self) -> None:
        """End the copy running now and say nothing of it, for a document that is being closed."""
        self.__end()

    def __end(self) -> None:
        """Forget the copy running now, and stop its thread before its next image."""
        self.__stop.set()
        self.__delay.stop()
        self.__plan = None

    def __run(self, relay: PoolRelay, plan: ExportPlan, stop: threading.Event) -> None:
        """Stage the images and post what came of it through ``relay``, never from this object, which the GUI thread may
        be deleting meanwhile (worker thread).

        :param relay: the application's relay.
        :param plan: what to stage.
        :param stop: ends it.
        """
        told = time.monotonic()

        def goes_on(done: int) -> bool:
            """Say how far this is, now and then, and whether to go on."""
            nonlocal told
            if stop.is_set():
                return False
            now = time.monotonic()
            if now - told >= PROGRESS_INTERVAL:
                told = now
                relay.post(self, self.__on_progress, plan, done)
            return True

        try:
            staged = self.__exporter.stage(plan, goes_on)
        except Exception:  # pylint: disable=broad-exception-caught
            # the copy has to end whatever happens: with no answer, its banner would stand for good
            LOG.exception("Could not copy images out")
            staged = StagedImages(plan, (), None)
        relay.post(self, self.__on_staged, staged)

    def __on_progress(self, plan: ExportPlan, done: int) -> None:
        """Take how far a copy is, unless it is no longer the one running (GUI thread).

        :param plan: the copy's plan.
        :param done: how many images are done.
        """
        if plan is not self.__plan:
            return
        self.__done = done
        self.changed.emit()

    def __on_staged(self, staged: StagedImages) -> None:
        """Put the staged files on the clipboard, unless their copy is no longer the one running (GUI thread).

        One that is not what would go out by now starts over: an original staged before redacted exports were turned on
        is not to leave after it.

        :param staged: what was staged.
        """
        if staged.plan is not self.__plan:
            return
        if not self.__exporter.is_current(staged.plan):
            LOG.info("Copying %d images anew: what is redacted has changed", len(self.__indexes))
            self.copy(staged.plan.source, self.__indexes)
            return
        self.__end()
        self.changed.emit()
        mime = staged.mime_data()
        if mime is not None:
            QGuiApplication.clipboard().setMimeData(mime)
        self.finished.emit(staged.report)
