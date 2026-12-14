"""Tests for `rehuco_core.scraping.scrapers_settings`: the scrapers' settings as a scrape reads them."""

from dataclasses import dataclass
from pathlib import Path
from typing import Final

from rehuco_core.scraping.scrapers_settings import Browser, ScrapersSettings, current_key, scraper_key

DATA: Final = Path(Path.cwd().anchor) / "data"
"""A profile's data folder; nothing is read there."""


def test_effective_scripts_folder_is_scrapers_inside_the_data_folder_when_none_is_configured() -> None:
    """An empty ``scripts_folder`` resolves to ``scrapers`` inside the data folder (#761).

    **Test steps:**

    * build settings with no configured folder
    * verify the effective folder is ``scrapers`` under the data folder
    """
    assert ScrapersSettings(data_folder=DATA).effective_scripts_folder == DATA / "scrapers"


def test_effective_scripts_folder_is_the_configured_one_when_set() -> None:
    """A configured ``scripts_folder`` wins over the data folder's (#761).

    **Test steps:**

    * build settings with a configured folder
    * verify the effective folder is that one
    """
    configured = Path(Path.cwd().anchor) / "mine"

    assert ScrapersSettings(data_folder=DATA, scripts_folder=str(configured)).effective_scripts_folder == configured


def test_persona_folder_is_per_browser_inside_the_data_folder() -> None:
    """Each browser's persona lives in its own folder under ``persona`` in the data folder (#761).

    **Test steps:**

    * build settings with no override
    * verify Firefox's and Edge's folders
    """
    settings = ScrapersSettings(data_folder=DATA)

    assert settings.persona_folder(Browser.FIREFOX) == DATA / "persona" / "firefox"
    assert settings.persona_folder(Browser.EDGE) == DATA / "persona" / "edge"


def test_a_persona_override_is_used_whatever_the_browser() -> None:
    """A persona override names the profile folder for every browser (#761).

    **Test steps:**

    * build settings with an override
    * verify Firefox's and Chrome's folders are both the override
    """
    override = Path(Path.cwd().anchor) / "profile"
    settings = ScrapersSettings(data_folder=DATA, persona_override=override)

    assert settings.persona_folder(Browser.FIREFOX) == override
    assert settings.persona_folder(Browser.CHROME) == override


def test_uses_browser_is_true_for_a_needs_browser_scraper_even_when_not_ticked() -> None:
    """A scraper declaring `needs_browser` always uses the browser, whether or not it is in
    :attr:`ScrapersSettings.browser_scrapers` (#278).

    **Test steps:**

    * build settings ticking nothing
    * verify a `needs_browser` scraper still answers `True`
    """

    @dataclass
    class GatedScraper:  # pylint: disable=missing-class-docstring
        needs_browser: bool = True

    assert ScrapersSettings(data_folder=DATA).uses_browser(GatedScraper()) is True


def test_uses_browser_follows_the_ticked_set_for_an_optional_scraper() -> None:
    """A scraper that does not declare `needs_browser` uses the browser only when its key was ticked
    (#278).

    **Test steps:**

    * build a scraper and compute its key
    * verify settings ticking nothing answer `False`, and settings ticking its key answer `True`
    """

    @dataclass
    class PlainScraper:  # pylint: disable=missing-class-docstring
        needs_browser: bool = False

    scraper = PlainScraper()
    key = scraper_key(scraper)

    assert ScrapersSettings(data_folder=DATA).uses_browser(scraper) is False
    assert ScrapersSettings(data_folder=DATA, browser_scrapers=frozenset({key})).uses_browser(scraper) is True


def test_scraper_key_is_the_classs_module_and_qualname() -> None:
    """A scraper's key names its class by module and qualname -- stable across reloads for a scripts-
    folder scraper, whose module is always prefixed the same way (#278).

    **Test steps:**

    * build a scraper
    * verify its key matches ``<module>.<qualname>``
    """

    @dataclass
    class SomeScraper:  # pylint: disable=missing-class-docstring
        needs_browser: bool = False

    assert scraper_key(SomeScraper()) == f"{SomeScraper.__module__}.{SomeScraper.__qualname__}"


def test_current_key_names_a_built_in_that_moved_and_nothing_else() -> None:
    """Only a key under the old sites package, other than Fab's library class, is respelled (#761).

    **Test steps:**

    * ask for the current spelling of a moved built-in's key, Fab's library class's, and a script's
    * verify only the first changed
    """
    assert current_key("rehuco_agent.scraping.sites.wingfox.Wingfox") == "rehuco_core.scraping.sites.wingfox.Wingfox"
    assert (
        current_key("rehuco_agent.scraping.sites.fab_library.FabLibrary")
        == "rehuco_agent.scraping.sites.fab_library.FabLibrary"
    )
    assert current_key("rehuco_user_scrapers.a.B") == "rehuco_user_scrapers.a.B"
