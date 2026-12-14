"""One scrape run to its end in place, re-fetching as its scraper asks ([[acquisition-tooling#scrape-job]])."""

import random
import time
from collections.abc import Callable
from typing import cast

from .protocols import RefetchRequestedError
from .registry import ScraperRegistry
from .results import ScrapeResult
from .scrape_attempt import (
    MAX_REFETCHES,
    REFETCH_COUNTDOWN_MESSAGE,
    REFETCH_GAVE_UP_MESSAGE,
    ScrapeAttempt,
    ScrapeError,
    refetch_delay,
)
from .scrapers_settings import ScrapersSettings


def scrape_with_refetches(  # pylint: disable=too-many-arguments
    url: str,
    registry: ScraperRegistry,
    settings: ScrapersSettings,
    *,
    announce: Callable[[str], None],
    sleep: Callable[[float], None] = time.sleep,
    choose: Callable[[float, float], float] = random.uniform,
) -> ScrapeResult:
    """Run one scrape's attempts synchronously: the first at once, and each re-fetch the scraper asks for
    (`~.protocols.RefetchRequestedError`) after sleeping a pause that grows with each one
    (`~.scrape_attempt.refetch_delay`), up to `~.scrape_attempt.MAX_REFETCHES` of them
    ([[acquisition-tooling#scrape-job]]).

    The console's counterpart of the agent's timer-driven loop (`rehuco_agent.documents.scrape_actions.ScrapeActions`):
    a console call has no event loop to wait on and no pool slot to spare, so sleeping here is the plain answer.

    :param url: the page to scrape first.
    :param registry: where to look up a matching scraper.
    :param settings: where the browser choice, the persona's folder and the **Use browser** picks come from.
    :param announce: told each wait before it starts, as one line (:data:`~.scrape_attempt.REFETCH_COUNTDOWN_MESSAGE`).
    :param sleep: waits that many seconds -- `time.sleep`, or a test's stand-in.
    :param choose: draws a value from a ``(min, max)`` range -- `random.uniform`, or a test's stand-in.
    :returns: the result of the first attempt that produced one.
    :raises ScrapeError: an attempt failed, or the re-fetches ran out.
    """
    attempt = 1
    while True:
        try:
            return ScrapeAttempt(url, registry, settings=settings).scrape()
        except RefetchRequestedError as request:
            if attempt > MAX_REFETCHES:
                raise ScrapeError(
                    REFETCH_GAVE_UP_MESSAGE.format(message=request.message, count=MAX_REFETCHES + 1)
                ) from request
            # not runtime checks: ScrapeAttempt.scrape fills both before raising (its own :raises: says so)
            url = cast(str, request.url)
            delay = refetch_delay(cast(tuple[float, float], request.delay), attempt, choose)
            attempt += 1
            announce(
                REFETCH_COUNTDOWN_MESSAGE.format(
                    message=request.message, url=url, seconds=round(delay), attempt=attempt, attempts=MAX_REFETCHES + 1
                )
            )
            sleep(delay)
