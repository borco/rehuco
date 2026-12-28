"""Tests for `ProfileSettings`: what a console scrape reads of the agent's profile, without Qt (#762).

The settings file is given as the text ``QSettings`` writes (`test_agent_settings_file.py` holds how each value is
read); the file system is never touched but by one test, whose read is patched.
"""

from pathlib import Path
from typing import Final

from pytest import mark, param
from pytest_mock import MockerFixture
from rehuco_core import AppFolders, ReplacementRule
from rehuco_core.agent_settings_file import AGENT_SETTINGS_FILE_NAME, AgentSettingsFile
from rehuco_core.replacement_rule import DEFAULT_RULES
from rehuco_core.scraping.profile_settings import ProfileSettings
from rehuco_core.scraping.scrapers_settings import Browser

FOLDERS: Final = AppFolders(
    settings=Path(Path.cwd().anchor) / "config",
    data=Path(Path.cwd().anchor) / "data",
    cache=Path(Path.cwd().anchor) / "cache",
)
"""A profile's folders, its settings apart from its data, as on Linux."""

PROFILE_TEXT: Final = (
    "[identity]\r\n"
    "username=Ioan C\u0103lin\r\n"
    "\r\n"
    "[location_replacements]\r\n"
    "configured=true\r\n"
    'rules\\1\\text=" & "\r\n'
    "rules\\1\\replacement=_and_\r\n"
    "rules\\1\\is_regex=false\r\n"
    "rules\\size=1\r\n"
    "\r\n"
    "[scrapers]\r\n"
    "scripts_folder=C:\\\\Users\\\\me\\\\Scripts\r\n"
    "browser=chrome\r\n"
    "show_browser=true\r\n"
    "browser_scrapers=rehuco_agent.scraping.sites.udemy.Udemy, rehuco_agent.scraping.sites.fab_library.FabLibrary, "
    "rehuco_user_scrapers.mine.Mine\r\n"
)
"""A profile the agent has saved every setting of, as ``QSettings`` writes it."""


def profile(text: str) -> ProfileSettings:
    """The settings a profile's file holds.

    :param text: the file's text.
    :returns: the settings.
    """
    return ProfileSettings.of(AgentSettingsFile.parse(text), FOLDERS)


def test_a_saved_profile_reads_as_the_agent_loads_it() -> None:
    """Every setting the agent saved is read as its own loaders read it: the scripts folder, the browser, show-browser,
    the Use browser picks, the rules and the username (#762).

    **Test steps:**

    * read a profile with each setting saved
    * verify each, the data folder from the profile's folders
    """
    settings = profile(PROFILE_TEXT)

    assert settings.scrapers.data_folder == FOLDERS.data
    assert settings.scrapers.scripts_folder == "C:\\Users\\me\\Scripts"
    assert settings.scrapers.browser is Browser.CHROME
    assert settings.scrapers.show_browser is True
    assert settings.replacement_rules == (ReplacementRule(" & ", "_and_"),)
    assert settings.username == "Ioan C\u0103lin"


def test_a_pick_saved_before_the_move_or_of_the_agents_fab_counts_for_the_scraper_here() -> None:
    """A **Use browser** tick saved under the agent's old module names is read as the class is named now, and a tick
    of the agent's Fab, which reads a library too, counts for core's `Fab`; a script's stays as it is.

    **Test steps:**

    * read a profile ticking a moved built-in, the agent's Fab and a script
    * verify the three keys as core names them
    """
    assert profile(PROFILE_TEXT).scrapers.browser_scrapers == {
        "rehuco_core.scraping.sites.udemy.Udemy",
        "rehuco_core.scraping.sites.fab.Fab",
        "rehuco_user_scrapers.mine.Mine",
    }


def test_a_profile_with_no_settings_reads_as_a_fresh_install(mocker: MockerFixture) -> None:
    """A profile whose settings file is not there reads as the agent starts on none: Firefox headless, no picks, the
    scripts folder inside the data folder, the shipped rules and the login name.

    **Test steps:**

    * load a profile whose file is not there, the login name patched
    * verify each default, and that the file looked for is the agent's, in the settings folder
    """
    read = mocker.patch.object(Path, "read_bytes", autospec=True, side_effect=FileNotFoundError)
    mocker.patch("rehuco_core.default_username.getpass.getuser", return_value="login")

    settings = ProfileSettings.load(FOLDERS)

    read.assert_called_once_with(FOLDERS.settings / AGENT_SETTINGS_FILE_NAME)
    assert settings.scrapers.browser is Browser.FIREFOX
    assert settings.scrapers.show_browser is False
    assert settings.scrapers.browser_scrapers == frozenset()
    assert settings.scrapers.effective_scripts_folder == FOLDERS.data / "scrapers"
    assert settings.replacement_rules == DEFAULT_RULES
    assert settings.username == "login"


@mark.parametrize(
    ("text", "expected"),
    [
        param("[scrapers]\nbrowser=safari\n", Browser.FIREFOX, id="unknown browser"),
        param("[scrapers]\nbrowser=edge\n", Browser.EDGE, id="edge"),
    ],
)
def test_a_browser_no_persona_drives_reads_as_firefox(text: str, expected: Browser) -> None:
    """A stored browser the persona cannot drive reads as Firefox, as the agent's loader reads it.

    **Test steps:**

    * read a profile naming a browser
    * verify the browser
    """
    assert profile(text).scrapers.browser is expected


def test_a_rule_table_saved_empty_stays_empty() -> None:
    """A table the user emptied and saved is empty, not the shipped seed: only one never saved is the seed.

    **Test steps:**

    * read a profile whose table was saved with no rows
    * verify no rules
    """
    assert not profile("[location_replacements]\nconfigured=true\nrules\\size=0\n").replacement_rules


@mark.parametrize(("stored", "expected"), [("   ", "login"), ("???", "login"), (" a   b ", "a b")])
def test_a_username_is_read_as_the_agent_reads_it(mocker: MockerFixture, stored: str, expected: str) -> None:
    """A username saved as spaces alone, or that no file can be named by, is no name: the login name stands for it.

    **Test steps:**

    * read a profile with a username, the login name patched
    * verify the name, cleaned, or the login name
    """
    mocker.patch("rehuco_core.default_username.getpass.getuser", return_value="login")

    assert profile(f'[identity]\nusername="{stored}"\n').username == expected
