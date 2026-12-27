"""The catalog the node serves: the one the agent has open, and what of its roots this machine reaches
([[mounts-and-storage#nodes-serve-mounted]], #515).

The node has no roots of its own. It reads the open ``.rehuco``'s path from the agent's settings file and this
machine's root mappings from the folder the two share, and writes neither. The catalog may sit on a share, so it is
read on a daemon thread: a share that is off never holds a request or the heartbeat.
"""

import logging
import threading
import time
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Final
from uuid import UUID

from borco_core.path_presence import Presence, presence_of
from rehuco_core import (
    ROOT_MAPPINGS_FILE_NAME,
    AppFolders,
    RehucoFile,
    RootMappings,
    WatchRules,
    default_username,
    rehudb_path,
    usable_username,
)
from rehuco_core.agent_settings_file import AGENT_SETTINGS_FILE_NAME, AgentSettingsFile
from rehuco_core.bookmarks import (
    BOOKMARKS_FOLDER_NAME,
    CHOSEN_BOOKMARKS_FILES_KEY,
    bookmarks_file_name,
    read_chosen_bookmarks_files,
)
from rehuco_core.default_username import CURRENT_USERNAME_KEY, IDENTITY_GROUP

LOG: Final = logging.getLogger(__name__)

CURRENT_CATALOG_KEY: Final = "rehuco/current_path"
"""Where the agent keeps the open catalog's path, in its settings file."""

AGENT_USERNAME_KEY: Final = f"{IDENTITY_GROUP}/{CURRENT_USERNAME_KEY}"
"""Where it keeps its own user's name."""

MARK_FILE_VIEWED_KEY: Final = "videos/mark_file_viewed_at_end"
MARK_TUTORIAL_VIEWED_KEY: Final = "videos/mark_tutorial_viewed_on_last_file"
"""Where it keeps the two rules of what counts as viewed, both on when absent."""

REFRESH_SECONDS: Final = 5.0
"""How long what was read is served before it is read again."""


@dataclass(frozen=True)
class ServedRoot:
    """One root of the open catalog that this machine has a mapping for.

    :param label: its name.
    :param reachable: whether its folder answers now.
    :param root_id: its id, the same in every catalog.
    :param path: its folder on this machine, never in an answer.
    """

    label: str
    reachable: bool
    root_id: UUID
    path: Path


@dataclass(frozen=True)
class CatalogFiles:
    """Where the open catalog's own files are on this machine, for the web pages to read (#440).

    :param rehuco_id: the catalog's id.
    :param cache_path: its cache.
    :param bookmarks_folder: the folder of the users' bookmarks files.
    :param chosen_bookmarks: the files chosen instead, by the name a file has in that folder.
    """

    rehuco_id: UUID
    cache_path: Path
    bookmarks_folder: Path
    chosen_bookmarks: Mapping[str, str] = field(default_factory=dict)

    def bookmarks_path(self, username: str) -> Path:
        """The file of a user's bookmarks.

        :param username: the user.
        """
        name = bookmarks_file_name(self.rehuco_id, username)
        chosen = self.chosen_bookmarks.get(name, "")
        return Path(chosen) if chosen else self.bookmarks_folder / name


@dataclass(frozen=True)
class CatalogState:
    """What there is to serve.

    :param open: whether the agent has a catalog open, one this node can read.
    :param roots: the catalog's mapped roots, in its order.
    :param files: where the catalog's files are; ``None`` when none is open.
    :param agent_username: the agent's own user, who every record is opened as.
    :param watch_rules: when a video, and the tutorial, count as viewed.
    """

    open: bool = False
    roots: tuple[ServedRoot, ...] = ()
    files: CatalogFiles | None = None
    agent_username: str = field(default_factory=default_username)
    watch_rules: WatchRules = WatchRules()


class ServedCatalog:
    """Keeps a recent :class:`CatalogState`, read in the background.

    :param folders: the app folders the agent and the node share.
    """

    def __init__(self, folders: AppFolders) -> None:
        self.__folders: Final = folders
        self.__state = CatalogState()
        self.__reader: threading.Thread | None = None
        self.__read_at: float | None = None

    @property
    def state(self) -> CatalogState:
        """What was read last; nothing open until a first read lands."""
        return self.__state

    def refresh_later(self) -> None:
        """Read again on a daemon thread, unless a read still runs or the last one is recent."""
        if self.__reader is not None and self.__reader.is_alive():
            return
        now = time.monotonic()
        if self.__read_at is not None and now - self.__read_at < REFRESH_SECONDS:
            return
        self.__read_at = now
        self.__reader = threading.Thread(target=self.__refresh, name="served-catalog", daemon=True)
        self.__reader.start()

    def __refresh(self) -> None:
        """The reader thread's work: a read that fails is logged and serves nothing."""
        try:
            self.__state = self.read()
        except Exception:  # pylint: disable=broad-exception-caught
            # a daemon thread's exception would be printed and lost, leaving the last catalog served for good
            LOG.warning("could not read the open catalog", exc_info=True)
            self.__state = CatalogState()

    def read(self) -> CatalogState:
        """Read the open catalog now; blocks on whatever it lives on.

        :returns: what there is to serve.
        :raises OSError: when a file there cannot be read.
        :raises ValueError: when the catalog or the mappings cannot be understood.
        """
        settings = AgentSettingsFile.read(self.__folders.settings / AGENT_SETTINGS_FILE_NAME)
        path = settings.string(CURRENT_CATALOG_KEY)
        if not path:
            return CatalogState()
        catalog = RehucoFile.load(Path(path))
        mappings = RootMappings.load(self.__folders.data / ROOT_MAPPINGS_FILE_NAME)
        return CatalogState(
            open=True,
            roots=tuple(
                ServedRoot(root.label, presence_of(root.path) == Presence.PRESENT, root.root_id, root.path)
                for root in mappings.mapped(catalog)
            ),
            files=CatalogFiles(
                catalog.rehuco_id,
                rehudb_path(self.__folders.cache, catalog.rehuco_id),
                self.__folders.data / BOOKMARKS_FOLDER_NAME,
                read_chosen_bookmarks_files(settings.string(CHOSEN_BOOKMARKS_FILES_KEY, "{}")),
            ),
            agent_username=usable_username(settings.string(AGENT_USERNAME_KEY)) or default_username(),
            watch_rules=WatchRules(
                settings.boolean(MARK_FILE_VIEWED_KEY, True), settings.boolean(MARK_TUTORIAL_VIEWED_KEY, True)
            ),
        )
