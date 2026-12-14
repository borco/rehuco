"""Where the Scrapers settings page keeps the scripts folder, and the browser persona's own settings
([[acquisition-tooling#scraper-registry]], [[acquisition-tooling#browser-persona]]).

`rehuco_core.scraping.scrapers_settings.ScrapersSettings`, loaded from and saved to the app's ``.ini``: nothing
already on screen renders from this, it is read only when the shared registry reloads or a
`~rehuco_agent.scraping.scrape_job.ScrapeJob` picks a fetcher.
"""

from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Final, cast

from PySide6.QtCore import QSettings
from rehuco_core.scraping import scrapers_settings as core
from rehuco_core.scraping.scrapers_settings import (
    BROWSER_KEY,
    BROWSER_SCRAPERS_KEY,
    GROUP,
    SCRIPTS_FOLDER_KEY,
    SHOW_BROWSER_KEY,
    Browser,
)

from .persistent_settings import config_folder, persistent_settings

MOVED_SITES_PREFIX: Final = "rehuco_agent.scraping.sites."
"""How a built-in scraper's key began before the scrapers moved to `rehuco_core` (#761)."""

CORE_SITES_PREFIX: Final = "rehuco_core.scraping.sites."
"""How the same key begins once the scraper lives in `rehuco_core`."""

KEPT_SITE_KEYS: Final = frozenset({"rehuco_agent.scraping.sites.fab_library.FabLibrary"})
"""The keys under :data:`MOVED_SITES_PREFIX` whose class stayed in the agent, so they still name it."""


def current_key(key: str) -> str:
    """A stored **Use browser** key as the scraper's class is named now: a built-in that moved to `rehuco_core` is
    respelled, so its tick is not lost (#761); any other key is returned as is.

    :param key: the key as stored.
    :returns: the key to match against.
    """
    if key.startswith(MOVED_SITES_PREFIX) and key not in KEPT_SITE_KEYS:
        return CORE_SITES_PREFIX + key.removeprefix(MOVED_SITES_PREFIX)
    return key


@dataclass(kw_only=True)
class ScrapersSettings(core.ScrapersSettings):
    """The scrapers' settings as the app keeps them: its own data folder, loaded from and saved to its ``.ini``."""

    data_folder: Path = field(default_factory=config_folder)
    """The app's data folder (`~rehuco_agent.settings.persistent_settings.config_folder`)."""

    def load(self, settings: QSettings) -> None:
        """Replace the current value with what's in persistent storage; a built-in's key saved before the scrapers
        moved to `rehuco_core` is read as its current spelling (:func:`current_key`), and saved so by the next
        :meth:`save`.

        :param settings: the `QSettings` to read from.
        """
        settings.beginGroup(GROUP)
        self.scripts_folder = cast(str, settings.value(SCRIPTS_FOLDER_KEY, "", type=str))
        stored_browser = cast(str, settings.value(BROWSER_KEY, Browser.FIREFOX.value, type=str))
        try:
            self.browser = Browser(stored_browser)
        except ValueError:
            self.browser = Browser.FIREFOX
        self.show_browser = cast(bool, settings.value(SHOW_BROWSER_KEY, False, type=bool))
        stored_keys = cast(list[str], settings.value(BROWSER_SCRAPERS_KEY, [], type=list))
        self.browser_scrapers = frozenset(current_key(key) for key in stored_keys)
        settings.endGroup()

    def save(self, settings: QSettings) -> None:
        """Save the current value to persistent storage.

        :param settings: the `QSettings` to write to.
        """
        settings.beginGroup(GROUP)
        settings.setValue(SCRIPTS_FOLDER_KEY, self.scripts_folder)
        settings.setValue(BROWSER_KEY, self.browser.value)
        settings.setValue(SHOW_BROWSER_KEY, self.show_browser)
        settings.setValue(BROWSER_SCRAPERS_KEY, sorted(self.browser_scrapers))
        settings.endGroup()


@lru_cache(maxsize=1)
def shared_scrapers_settings() -> ScrapersSettings:
    """The single, process-wide `ScrapersSettings` instance, loaded from persistent storage on first
    call -- the same shape, and for the same reason, as `shared_checksum_settings`: the settings page's
    Save must be what the next registry reload and the next `ScrapeJob` read.

    :returns: the shared instance.
    """
    settings = ScrapersSettings()
    settings.load(persistent_settings())
    return settings
