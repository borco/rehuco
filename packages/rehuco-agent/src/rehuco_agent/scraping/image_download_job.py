"""Downloads one image URL and hands the bytes to the GUI thread ([[acquisition-tooling#drag-drop-aids]],
#73).

The image-acquisition counterpart of `~.scrape_job.ScrapeJob`, and built the same way: not a `TaskJob`,
never enqueued on the app-wide `rehuco_core.TaskQueue`, but run on `~.scraper_executor.ScraperExecutor`'s
own pool so several downloads (a scrape's whole ``images`` list, or one dropped URL) run concurrently
without blocking the GUI thread or waiting behind whatever the queue is doing.
"""

import logging
from collections.abc import Callable
from typing import Final

from PySide6.QtCore import QObject, Signal, SignalInstance
from rehuco_core.scraping.image_pipeline import acquire

from ..pool_relay import PoolRelay

LOG: Final = logging.getLogger(__name__)

DOWNLOAD_FAILURE: Final = "Could not download {url}: {error}"
"""What a failed download says, on the document's banner and so in its record (#709)."""


class ImageDownloadJob:
    """Fetches one image URL and hands the result to the GUI thread.

    Constructed for one URL and one already-assigned slot -- a scrape result's own numbering, or
    ``None`` for a plain drop, which takes the next free slot at write time.

    :param url: the image's URL.
    :param referrer: the page to send as the download's ``Referer``, or ``None`` when the site does
        not need one.
    :param slot: the ``<stem>NN`` slot this image is destined for, or ``None`` for the next free one.
    :param relay: where the outcome goes, on the GUI thread -- the caller's one :class:`Relay`, for the reason
        `~.scrape_job.ScrapeJob` takes one (#529).
    """

    def __init__(
        self, url: str, referrer: str | None, slot: int | None = None, *, relay: ImageDownloadJob.Relay
    ) -> None:
        self.__url: Final = url
        self.__referrer: Final = referrer
        self.__slot: Final = slot
        self.__relay: Final = relay
        # taken here, on the GUI thread, where every caller builds its jobs
        self.__pool_relay: Final = PoolRelay.instance()

    class Relay(QObject):
        """Carries finished downloads' outcomes across the thread boundary, for every job one caller runs (#529).

        One per caller, for the caller's lifetime, for the reason `~.scrape_job.ScrapeJob.Relay` is, and built the
        same way: its signals fire on the GUI thread, posted there through :class:`~rehuco_agent.pool_relay.PoolRelay`
        only while this relay still stands (#733). Every signal carries the job first.

        :param parent: the caller.
        """

        result_ready = Signal(object, object)
        """Fires on the GUI thread with the job and its `~.image_pipeline.AcquiredImage`, exactly once per job,
        only on success."""

        failed = Signal(object, object)
        """Fires on the GUI thread with the job and its exception, exactly once per job, whenever
        :attr:`result_ready` does not."""

    @property
    def url(self) -> str:
        """The image's URL."""
        return self.__url

    @property
    def slot(self) -> int | None:
        """The ``<stem>NN`` slot this download is destined for, or ``None`` for the next free one."""
        return self.__slot

    def run(self) -> None:
        """Do the work: fetch, emit -- the `~.scraper_executor.PoolJob` contract.

        Runs on whatever thread `~.scraper_executor.ScraperExecutor` hands it to. The blanket catch is
        the point, the same one `~.scrape_job.ScrapeJob.run` makes: an exception escaping a pool thread
        is printed by the pool and reaches no log dock. The failure is written by whoever shows it -- the
        document's banner, in :data:`DOWNLOAD_FAILURE`'s words, as its record (#709) -- and here only when its document
        closed meanwhile and nobody will.
        """
        try:
            result = acquire(self.__url, self.__referrer)
        except Exception as error:  # pylint: disable=broad-exception-caught
            message = DOWNLOAD_FAILURE.format(url=self.__url, error=error)
            # nobody will show it when its document closed meanwhile, so it is written then, about that document
            self.__pool_relay.post(
                self.__relay,
                self.__emit,
                lambda relay: relay.failed,
                error,
                orphaned=lambda: LOG.warning("%s", message),
            )
            return
        self.__pool_relay.post(self.__relay, self.__emit, lambda relay: relay.result_ready, result)

    def __emit(self, pick: Callable[[ImageDownloadJob.Relay], SignalInstance], payload: object) -> None:
        """Emit one of the relay's signals with this job and ``payload`` (GUI thread, the relay still there).

        :param pick: which of the relay's signals.
        :param payload: what it carries after the job.
        """
        pick(self.__relay).emit(self, payload)
