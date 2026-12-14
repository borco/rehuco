"""The scripts folder and the browser persona's settings, as a scrape reads them
([[acquisition-tooling#scraper-registry]], [[acquisition-tooling#browser-persona]]).

A plain `@dataclass` with no storage of its own: the agent loads it from its ``.ini``
(`rehuco_agent.settings.scrapers_settings`), and anything else builds it from whatever it has read.
"""

from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Final

GROUP: Final = "scrapers"
SCRIPTS_FOLDER_KEY: Final = "scripts_folder"
BROWSER_KEY: Final = "browser"
SHOW_BROWSER_KEY: Final = "show_browser"
BROWSER_SCRAPERS_KEY: Final = "browser_scrapers"

SCRIPTS_FOLDER_NAME: Final = "scrapers"
"""The scripts folder's name inside the data folder, when no other is configured."""

PERSONA_FOLDER_NAME: Final = "persona"
"""The folder inside the data folder that holds one persona profile per browser."""

MOVED_SITES_PREFIX: Final = "rehuco_agent.scraping.sites."
"""How a built-in scraper's key began before the scrapers moved to `rehuco_core` (#761)."""

CORE_SITES_PREFIX: Final = "rehuco_core.scraping.sites."
"""How the same key begins once the scraper lives in `rehuco_core`."""

FAB_LIBRARY_KEY: Final = "rehuco_agent.scraping.sites.fab_library.FabLibrary"
"""The key of the agent's Fab scraper, which reads a library too and stayed in the agent (#761)."""

KEPT_SITE_KEYS: Final = frozenset({FAB_LIBRARY_KEY})
"""The keys under :data:`MOVED_SITES_PREFIX` whose class stayed in the agent, so they still name it."""


class Browser(StrEnum):
    """A browser the persona can drive -- every one Selenium Manager resolves a driver for and that
    takes a profile directory of its own. Safari has no such option, so it is left out."""

    FIREFOX = "firefox"
    CHROME = "chrome"
    EDGE = "edge"


@dataclass(kw_only=True)
class ScrapersSettings:
    """Where the user's own scraper scripts live, and the browser persona's own settings.

    :attr:`scripts_folder` is stored as the page left it; what `~.registry.ScraperRegistry` reads is
    :attr:`effective_scripts_folder`, the value it resolves to.
    """

    data_folder: Path
    """The profile's data folder, where the default scripts folder and the persona profiles live."""

    scripts_folder: str = ""
    """The configured scripts folder, or empty to use :data:`SCRIPTS_FOLDER_NAME` inside :attr:`data_folder`."""

    browser: Browser = Browser.FIREFOX
    """Which browser the persona uses."""

    show_browser: bool = False
    """Whether a scrape shows its browser window rather than running headless -- a debugging switch."""

    browser_scrapers: frozenset[str] = field(default_factory=frozenset)
    """Keys (see `scraper_key`) of scrapers the user ticked **Use browser** for, beside every scraper
    whose own `~.protocols.SiteScraper.needs_browser` already forces it."""

    persona_override: Path | None = None
    """A profile folder to use in place of :attr:`browser`'s own under :attr:`data_folder`, or `None`."""

    @property
    def effective_scripts_folder(self) -> Path:
        """The folder `~.registry.ScraperRegistry.reload` actually scans: :attr:`scripts_folder` when set, else
        :data:`SCRIPTS_FOLDER_NAME` inside :attr:`data_folder`.
        """
        return Path(self.scripts_folder) if self.scripts_folder else self.data_folder / SCRIPTS_FOLDER_NAME

    def persona_folder(self, browser: Browser) -> Path:
        """Where ``browser``'s scraper persona profile lives -- the app's own browser identity, never the
        user's everyday one ([[acquisition-tooling#browser-persona]]).

        **This is a credential store.** It is never inside a resource folder, and nothing the app copies or
        syncs ever touches it. One folder per browser, since a Firefox profile and a Chromium user-data
        directory are not interchangeable formats; :attr:`persona_override`, when set, is used whatever the browser.

        :param browser: which browser's persona to locate.
        :returns: the persona folder. Not created by this call.
        """
        if self.persona_override is not None:
            return self.persona_override
        return self.data_folder / PERSONA_FOLDER_NAME / browser.value

    def uses_browser(self, scraper: object) -> bool:
        """Whether ``scraper`` is fetched through the persona browser: either it declares
        `~.protocols.SiteScraper.needs_browser`, or the user ticked it in the Scrapers table.

        :param scraper: the scraper a scrape resolved to.
        :returns: whether the persona browser, not plain HTTP, should fetch its page.
        """
        if getattr(scraper, "needs_browser", False):
            return True
        return scraper_key(scraper) in self.browser_scrapers


def current_key(key: str) -> str:
    """A stored **Use browser** key as the scraper's class is named now: a built-in that moved to `rehuco_core` is
    respelled, so its tick is not lost (#761); any other key is returned as is.

    :param key: the key as stored.
    :returns: the key to match against.
    """
    if key.startswith(MOVED_SITES_PREFIX) and key not in KEPT_SITE_KEYS:
        return CORE_SITES_PREFIX + key.removeprefix(MOVED_SITES_PREFIX)
    return key


def scraper_key(scraper: object) -> str:
    """A stable identity for ``scraper``'s class, to key :attr:`ScrapersSettings.browser_scrapers` by.

    A user script's module is prefixed ``rehuco_user_scrapers.`` by `~.registry.ScraperRegistry`, so a key stays
    the same across reloads as long as the file's stem does not change.

    :param scraper: a scraper instance (built-in or from the scripts folder).
    :returns: ``"<module>.<qualname>"`` of its class.
    """
    cls = type(scraper)
    return f"{cls.__module__}.{cls.__qualname__}"
