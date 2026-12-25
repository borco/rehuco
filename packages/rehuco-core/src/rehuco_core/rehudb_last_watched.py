"""When each user last watched a tutorial, read off its per-user sidecars for the catalog cache (#794,
[[field-schema#watch-progress]], [[data-model#scan-and-staleness]]).

**Apart from the record's own read.** A player writes its position every few seconds, and only to the user's sidecar
([[data-model#single-file]]): the ``.rehu`` keeps its modification time, and nothing a browser shows changes. So the
sidecars have a signature of their own on the row, and only they are read when it differs.
"""

import logging
import os
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Final

from .checksum_record import parse_verified, verified_stamp
from .plugins import TUTORIAL_PLUGIN
from .rehudb import LastWatched
from .user_sidecars import UserSidecarError, read_user_sidecar, user_sidecar_names
from .watch_progress import LAST_WATCHED_KEY

LOG: Final = logging.getLogger(__name__)


class LastWatchedReader:
    """Reads the sidecars of records, listing each folder once however many of its records are asked about.

    One is made per batch of records: a sidecar created after its folder was listed is the next batch's to find.
    """

    def __init__(self) -> None:
        self.__listed: Final[dict[Path, dict[str, dict[str, str]]]] = {}

    def read_beside(self, record: Path, known: str) -> LastWatched | None:
        """Read a record's sidecars unless they are the ones its row was read from.

        :param record: the ``.rehu``, as it is now.
        :param known: the signature on its row; empty for none.
        :returns: what they hold, or ``None`` when there is nothing to write (:meth:`read`), or the folder would not
            list.
        """
        folder = record.parent
        if folder not in self.__listed:
            try:
                self.__listed[folder] = user_sidecar_names(os.listdir(folder))
            except OSError as error:
                LOG.debug("%s did not list; what its sidecars held is kept: %s", folder, error)
                return None
        return self.read(folder, self.__listed[folder].get(record.stem.casefold(), {}), known)

    @classmethod
    def read(cls, folder: Path, names: Mapping[str, str], known: str) -> LastWatched | None:
        """Read one record's sidecars unless they are the ones its row was read from.

        A sidecar that cannot be read costs its own user only, and is left out of the signature, so it is tried again
        the next time the record is looked at.

        :param folder: the record's folder, as it is now.
        :param names: each sidecar's file name, by its user's slug.
        :param known: the signature on the record's row; empty for none.
        :returns: what they hold; ``None`` when the row is current, or a sidecar went away since the folder was listed
            -- the record was renamed or its state is being changed, and the next look settles it.
        """
        stamps: dict[str, str] = {}
        try:
            for slug, name in names.items():
                stat = os.stat(folder / name)
                stamps[slug] = f"{slug}:{stat.st_mtime_ns}:{stat.st_size}"
            if cls.__signature(stamps) == known:
                return None
            users: list[tuple[str, str]] = []
            for slug, name in names.items():
                try:
                    watched = cls.__last_watched(read_user_sidecar(folder / name, slug).fields)
                except FileNotFoundError:
                    raise
                except (OSError, UserSidecarError) as error:
                    LOG.debug("When %s was last watched is left out: %s", folder / name, error)
                    del stamps[slug]
                    continue
                if watched is not None:
                    users.append((slug, watched))
        except OSError as error:
            LOG.debug("The sidecars in %s changed as they were read: %s", folder, error)
            return None
        signature = cls.__signature(stamps)
        return None if signature == known else LastWatched(signature, tuple(users))

    @staticmethod
    def __signature(stamps: Mapping[str, str]) -> str:
        """The signature a row keeps of its record's sidecars.

        :param stamps: each sidecar's slug, modification time and size, by its slug.
        :returns: them in slug order; empty for none.
        """
        return "\n".join(stamps[slug] for slug in sorted(stamps))

    @staticmethod
    def __last_watched(fields: Mapping[str, Any]) -> str | None:
        """When a sidecar's user last watched the tutorial.

        :param fields: the sidecar's fields, by block.
        :returns: the time in UTC to the second, so that text order is time order; ``None`` when there is none, or the
            stored value is no time.
        """
        block = fields.get(TUTORIAL_PLUGIN.key)
        moment = parse_verified(block.get(LAST_WATCHED_KEY)) if isinstance(block, dict) else None
        if moment is None:
            return None
        try:
            return verified_stamp(moment)
        except OverflowError:  # a time at the end of the calendar, taken to UTC
            return None
