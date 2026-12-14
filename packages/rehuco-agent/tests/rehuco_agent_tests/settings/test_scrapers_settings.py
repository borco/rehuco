"""Tests for ScrapersSettings: where the Scrapers settings page keeps the scripts folder and the
browser persona's own settings (#269, #278).

Uses a hand-rolled in-memory stand-in for ``QSettings`` (see ``test_main_window_settings.py`` for the
same rationale) rather than a real one or ``tmp_path``.
"""

from collections.abc import Iterator
from pathlib import Path
from typing import Any

from pytest import fixture
from pytest_mock import MockerFixture
from rehuco_agent.settings import scrapers_settings
from rehuco_agent.settings.persistent_settings import config_folder
from rehuco_agent.settings.scrapers_settings import (
    ScrapersSettings,
    current_key,
    shared_scrapers_settings,
)
from rehuco_core.scraping.scrapers_settings import Browser


# region fixtures
# Mirrors every other settings test's FakeSettings exactly -- kept as a separate copy rather than a
# shared import, matching this codebase's settings-test convention.
# pylint: disable=duplicate-code
class FakeSettings:  # pylint: disable=invalid-name,missing-function-docstring,redefined-builtin
    """A minimal in-memory stand-in for the ``QSettings`` group/value API."""

    def __init__(self) -> None:
        self.__data: dict[str, Any] = {}
        self.__group = ""

    def beginGroup(self, name: str) -> None:  # noqa: N802
        self.__group = f"{name}/"

    def endGroup(self) -> None:  # noqa: N802
        self.__group = ""

    def setValue(self, key: str, value: Any) -> None:  # noqa: N802
        self.__data[self.__group + key] = value

    def value(self, key: str, default: Any = None, type: Any = None) -> Any:  # noqa: A002, N802
        del type
        return self.__data.get(self.__group + key, default)


@fixture
def settings() -> FakeSettings:
    """A fresh in-memory settings stand-in."""
    return FakeSettings()


# pylint: enable=duplicate-code


@fixture(autouse=True)
def clear_shared_instance_cache(mocker: MockerFixture) -> Iterator[None]:
    """Clear the ``lru_cache``-backed singleton before and after every test, and patch
    ``persistent_settings`` so the default scripts folder never reaches the developer's real
    config directory (see ``test_markdown_rendering_settings.py`` for the full rationale)."""
    mocker.patch.object(scrapers_settings, "persistent_settings", return_value=FakeSettings())
    shared_scrapers_settings.cache_clear()
    yield
    shared_scrapers_settings.cache_clear()


# endregion


def test_effective_scripts_folder_falls_back_to_the_default_when_empty() -> None:
    """An empty ``scripts_folder`` resolves to ``scrapers`` under this app's own config directory -- not
    to a blank path, and not to the organization directory alone, which every borco app shares (#269).

    **Test steps:**

    * build a settings object with no configured folder
    * verify the effective folder is ``scrapers`` under the config folder
    """
    settings_object = ScrapersSettings()

    assert settings_object.effective_scripts_folder == config_folder() / "scrapers"


def test_effective_scripts_folder_returns_the_configured_value() -> None:
    """A configured ``scripts_folder`` is returned as-is, not replaced by the default (#269).

    **Test steps:**

    * build a settings object with a configured folder
    * verify the effective folder matches it
    """
    settings_object = ScrapersSettings(scripts_folder="/my/scrapers")

    assert settings_object.effective_scripts_folder == Path("/my/scrapers")


def test_load_falls_back_to_empty_on_a_fresh_install(settings: FakeSettings) -> None:
    """With nothing persisted, loading yields an empty ``scripts_folder`` (#269).

    **Test steps:**

    * load a settings object from empty storage
    * verify the folder is empty
    """
    loaded = ScrapersSettings()
    loaded.load(settings)  # type: ignore[arg-type]

    assert loaded.scripts_folder == ""


def test_every_value_round_trips_through_storage(settings: FakeSettings) -> None:
    """Saving and reloading reproduces the same configured folder (#269).

    **Test steps:**

    * save a settings object with a configured folder
    * load a fresh object from the same storage
    * verify the folder round-tripped
    """
    saved = ScrapersSettings(scripts_folder="/my/scrapers")
    saved.save(settings)  # type: ignore[arg-type]

    loaded = ScrapersSettings()
    loaded.load(settings)  # type: ignore[arg-type]

    assert loaded.scripts_folder == "/my/scrapers"


def test_persona_folder_is_nested_under_this_apps_config_directory_per_browser() -> None:
    """Each browser gets its own persona folder, nested under this app's config directory (#278).

    **Test steps:**

    * ask for Firefox's and Chrome's persona folders
    * verify both are nested under the app's config directory, by browser name
    """
    settings_object = ScrapersSettings()

    assert settings_object.persona_folder(Browser.FIREFOX) == config_folder() / "persona" / "firefox"
    assert settings_object.persona_folder(Browser.CHROME) == config_folder() / "persona" / "chrome"


def test_every_new_value_round_trips_through_storage(settings: FakeSettings) -> None:
    """Saving and reloading reproduces the browser, show-browser flag and ticked scrapers, alongside
    the folder (#278).

    **Test steps:**

    * save a settings object with every field set to a non-default value
    * load a fresh object from the same storage
    * verify every field round-tripped
    """
    saved = ScrapersSettings(
        scripts_folder="/my/scrapers",
        browser=Browser.CHROME,
        show_browser=True,
        browser_scrapers=frozenset({"a.B", "c.D"}),
    )
    saved.save(settings)  # type: ignore[arg-type]

    loaded = ScrapersSettings()
    loaded.load(settings)  # type: ignore[arg-type]

    assert loaded.browser == Browser.CHROME
    assert loaded.show_browser is True
    assert loaded.browser_scrapers == frozenset({"a.B", "c.D"})


def test_load_falls_back_to_firefox_and_nothing_ticked_on_a_fresh_install(settings: FakeSettings) -> None:
    """With nothing persisted, loading yields Firefox, showing off, and no ticked scrapers (#278).

    **Test steps:**

    * load a settings object from empty storage
    * verify the three defaults
    """
    loaded = ScrapersSettings()
    loaded.load(settings)  # type: ignore[arg-type]

    assert loaded.browser == Browser.FIREFOX
    assert loaded.show_browser is False
    assert loaded.browser_scrapers == frozenset()


def test_a_stored_browser_this_build_does_not_recognize_falls_back_to_firefox(settings: FakeSettings) -> None:
    """A browser name from an older or newer build that this one does not know falls back to Firefox,
    rather than raising (#278).

    **Test steps:**

    * store an unrecognized browser name
    * load a settings object from it
    * verify it fell back to Firefox
    """
    settings.setValue("scrapers/browser", "safari")

    loaded = ScrapersSettings()
    loaded.load(settings)  # type: ignore[arg-type]

    assert loaded.browser == Browser.FIREFOX


def test_the_shared_instance_is_loaded_once(mocker: MockerFixture, settings: FakeSettings) -> None:
    """The singleton reads persistent storage on first call and hands the same object back after
    (#269).

    **Test steps:**

    * seed storage with a folder and patch ``persistent_settings`` to return it
    * call the shared accessor twice
    * verify both calls returned the same object, holding the seeded folder
    """
    settings.setValue("scrapers/scripts_folder", "/my/scrapers")
    mocker.patch.object(scrapers_settings, "persistent_settings", return_value=settings)

    first = shared_scrapers_settings()
    second = shared_scrapers_settings()

    assert first is second
    assert first.scripts_folder == "/my/scrapers"


def test_a_built_in_key_saved_before_the_move_to_core_is_read_as_its_core_spelling(settings: FakeSettings) -> None:
    """A **Use browser** tick saved under a built-in's old ``rehuco_agent`` module is read under its
    ``rehuco_core`` one, so the tick is not lost; Fab's library class, which stayed, and a script's key are kept as
    stored (#761).

    **Test steps:**

    * store three keys: a moved built-in's, Fab's library class's, and a user script's
    * load a settings object from it
    * verify only the moved built-in's key was respelled
    """
    settings.setValue(
        "scrapers/browser_scrapers",
        [
            "rehuco_agent.scraping.sites.udemy.Udemy",
            "rehuco_agent.scraping.sites.fab_library.FabLibrary",
            "rehuco_user_scrapers.mine.Mine",
        ],
    )

    loaded = ScrapersSettings()
    loaded.load(settings)  # type: ignore[arg-type]

    assert loaded.browser_scrapers == frozenset(
        {
            "rehuco_core.scraping.sites.udemy.Udemy",
            "rehuco_agent.scraping.sites.fab_library.FabLibrary",
            "rehuco_user_scrapers.mine.Mine",
        }
    )


def test_a_respelled_key_is_saved_in_its_new_spelling(settings: FakeSettings) -> None:
    """The next save after loading an old key writes the new spelling (#761).

    **Test steps:**

    * store a moved built-in's old key and load it
    * save the loaded object back
    * verify storage now holds the ``rehuco_core`` key alone
    """
    settings.setValue("scrapers/browser_scrapers", ["rehuco_agent.scraping.sites.gumroad.Gumroad"])
    loaded = ScrapersSettings()
    loaded.load(settings)  # type: ignore[arg-type]

    loaded.save(settings)  # type: ignore[arg-type]

    assert settings.value("scrapers/browser_scrapers") == ["rehuco_core.scraping.sites.gumroad.Gumroad"]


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
