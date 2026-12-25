"""What a console scrape reads of the agent's profile, without Qt (#762): the scrapers' settings, the Location
Replacements and the username, from the agent's settings file (`~rehuco_core.agent_settings_file.AgentSettingsFile`).

Each value falls back as the agent's own loader does when the file or its key is absent, so a profile the agent never
ran in reads as a fresh install's.
"""

from dataclasses import dataclass
from typing import Self

from .. import AppFolders, ReplacementRule, default_username, usable_username
from ..agent_settings_file import AGENT_SETTINGS_FILE_NAME, AgentSettingsFile
from ..default_username import CURRENT_USERNAME_KEY, IDENTITY_GROUP
from ..replacement_rule import (
    CONFIGURED_KEY,
    DEFAULT_RULES,
    IS_REGEX_KEY,
    REPLACEMENT_KEY,
    RULES_KEY,
    SETTINGS_GROUP,
    TEXT_KEY,
)
from .scrapers_settings import (
    BROWSER_KEY,
    BROWSER_SCRAPERS_KEY,
    FAB_LIBRARY_KEY,
    GROUP,
    SCRIPTS_FOLDER_KEY,
    SHOW_BROWSER_KEY,
    Browser,
    ScrapersSettings,
    current_key,
)
from .sites.fab import Fab


@dataclass(frozen=True)
class ProfileSettings:
    """The part of a profile a scrape written to disk reads.

    :param scrapers: the scripts folder, the browser, its persona's folder and the **Use browser** picks.
    :param replacement_rules: the Location Replacements, in table order.
    :param username: who a written record is filed under.
    """

    scrapers: ScrapersSettings
    replacement_rules: tuple[ReplacementRule, ...]
    username: str

    @classmethod
    def load(cls, folders: AppFolders) -> Self:
        """Read a profile's settings file.

        :param folders: the profile's folders: the settings file is in ``settings``, the scripts folder and the persona
            profiles default to ``data``.
        :returns: what the profile says, each absent value as a fresh install has it.
        :raises OSError: the settings file is there and cannot be read.
        """
        return cls.of(AgentSettingsFile.read(folders.settings / AGENT_SETTINGS_FILE_NAME), folders)

    @classmethod
    def of(cls, file: AgentSettingsFile, folders: AppFolders) -> Self:
        """What a settings file's values say.

        :param file: the values.
        :param folders: the profile's folders.
        :returns: the settings.
        """
        return cls(
            scrapers=cls.scrapers_of(file, folders),
            replacement_rules=cls.rules_of(file),
            username=usable_username(file.string(f"{IDENTITY_GROUP}/{CURRENT_USERNAME_KEY}")) or default_username(),
        )

    @staticmethod
    def scrapers_of(file: AgentSettingsFile, folders: AppFolders) -> ScrapersSettings:
        """The scrapers' settings, as the agent loads them (`rehuco_agent.settings.scrapers_settings`).

        A tick of the agent's Fab scraper, which reads a library too and is not in `rehuco_core`, counts for `Fab`; a
        tick saved before the scrapers moved to `rehuco_core` is read as the class is named now (`current_key`).

        :param file: the values.
        :param folders: the profile's folders.
        :returns: the settings.
        """
        scrapers = file.group(GROUP)
        try:
            browser = Browser(scrapers.string(BROWSER_KEY, Browser.FIREFOX.value))
        except ValueError:
            browser = Browser.FIREFOX
        fab = f"{Fab.__module__}.{Fab.__qualname__}"
        keys = (current_key(key) for key in scrapers.strings(BROWSER_SCRAPERS_KEY))
        return ScrapersSettings(
            data_folder=folders.data,
            scripts_folder=scrapers.string(SCRIPTS_FOLDER_KEY),
            browser=browser,
            show_browser=scrapers.boolean(SHOW_BROWSER_KEY),
            browser_scrapers=frozenset(fab if key == FAB_LIBRARY_KEY else key for key in keys),
        )

    @staticmethod
    def rules_of(file: AgentSettingsFile) -> tuple[ReplacementRule, ...]:
        """The Location Replacements, as the agent loads them
        (`rehuco_agent.settings.location_replacements_settings`): a table never saved is the shipped seed, one saved
        empty is empty.

        :param file: the values.
        :returns: the rules, a row with no text or a bad regex kept, as `~rehuco_core.apply_location_replacements`
            passes it over.
        """
        table = file.group(SETTINGS_GROUP)
        if not table.boolean(CONFIGURED_KEY):
            return DEFAULT_RULES
        return tuple(
            ReplacementRule(row.string(TEXT_KEY), row.string(REPLACEMENT_KEY), is_regex=row.boolean(IS_REGEX_KEY))
            for row in table.array(RULES_KEY)
        )
