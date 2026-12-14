"""Tests for `rehuco_agent.scraping.shared_registry`: the app's one registry, over the saved scripts folder."""

from pathlib import Path

from pytest_mock import MockerFixture
from rehuco_agent.scraping.shared_registry import AGENT_SCRAPERS, shared_scraper_registry
from rehuco_agent.scraping.sites.fab_library import FabLibrary
from rehuco_agent.settings.scrapers_settings import shared_scrapers_settings
from rehuco_core.scraping.registry import BUILTIN_SCRAPERS
from rehuco_core.scraping.sites.fab import Fab


def test_shared_scraper_registry_is_a_singleton() -> None:
    """The shared accessor returns the same instance every call -- what lets the settings page's
    Reload and every `ScrapeJob` see the same state (#269).

    **Test steps:**

    * call `shared_scraper_registry` twice
    * verify both calls return the same object
    """
    assert shared_scraper_registry() is shared_scraper_registry()


def test_the_app_tries_fab_as_its_library_class_in_fab_s_place() -> None:
    """The app's built-ins are core's, in core's order, with `FabLibrary` where `Fab` stands, so Fab is one row
    on the Scrapers page (#761).

    **Test steps:**

    * compare the app's built-ins with core's, one by one
    * verify they differ only where core has `Fab`, which the app has as `FabLibrary`
    """
    assert len(AGENT_SCRAPERS) == len(BUILTIN_SCRAPERS)
    for ours, core in zip(AGENT_SCRAPERS, BUILTIN_SCRAPERS, strict=True):
        assert ours is (FabLibrary if core is Fab else core)


def test_the_shared_registry_reads_the_saved_scripts_folder_on_every_reload(mocker: MockerFixture) -> None:
    """A folder saved after the registry was built is the one its next reload scans (#761).

    **Test steps:**

    * build the shared registry, then save another scripts folder
    * reload, with every folder answering that it does not exist
    * verify the saved folder was the one looked for
    """
    registry = shared_scraper_registry()
    saved = shared_scrapers_settings().data_folder / "other-scripts"
    shared_scrapers_settings().scripts_folder = str(saved)
    is_dir = mocker.patch.object(Path, "is_dir", autospec=True, return_value=False)

    registry.reload()

    is_dir.assert_called_once_with(saved)
