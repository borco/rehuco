"""The app's one scraper registry: the saved scripts folder first, then the built-ins, Fab read as the store whose
library a scan reads ([[acquisition-tooling#scraper-registry]])."""

from functools import lru_cache
from typing import Final

from rehuco_core.scraping.protocols import SiteScraper
from rehuco_core.scraping.registry import BUILTIN_SCRAPERS, ScraperRegistry
from rehuco_core.scraping.sites.fab import Fab

from ..settings.scrapers_settings import shared_scrapers_settings
from .sites.fab_library import FabLibrary

AGENT_SCRAPERS: Final[tuple[type[SiteScraper], ...]] = tuple(
    FabLibrary if scraper is Fab else scraper for scraper in BUILTIN_SCRAPERS
)
"""The built-ins as the app tries them: `~rehuco_core.scraping.registry.BUILTIN_SCRAPERS`, with
`~.sites.fab_library.FabLibrary` -- Fab as a scraper and a library wizard in one class -- in `Fab`'s place."""


@lru_cache(maxsize=1)
def shared_scraper_registry() -> ScraperRegistry:
    """The single, process-wide `ScraperRegistry` both the Scrapers settings page and every `ScrapeJob`
    use -- without one shared instance, a Reload on the page would reload an object no job ever consults.

    :returns: the shared instance, already loaded from the configured scripts folder, which it reads again on every
        reload.
    """
    return ScraperRegistry(lambda: shared_scrapers_settings().effective_scripts_folder, AGENT_SCRAPERS)
