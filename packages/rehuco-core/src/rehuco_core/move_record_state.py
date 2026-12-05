"""How a record's move is written down in the saved queue (#339): the keys of its state, and how a root's id is read
back from it.

Split from :mod:`~rehuco_core.move_record_job`, whose module is at pylint's line cap (#719). Only that job writes these
keys and reads them back.
"""

from typing import Any, Final
from uuid import UUID

STATE_SOURCE_ROOT_KEY: Final = "source_root"
STATE_SOURCE_KEY: Final = "source"
STATE_DESTINATION_ROOT_KEY: Final = "destination_root"
STATE_INTO_KEY: Final = "into"
STATE_NAME_KEY: Final = "name"
STATE_MODE_KEY: Final = "mode"
STATE_PHASE_KEY: Final = "phase"
STATE_JOURNAL_KEY: Final = "journal"
STATE_VERIFIED_KEY: Final = "verified"
STATE_CLEANUP_KEY: Final = "cleanup"
STATE_CHECK_SOURCE_KEY: Final = "check_source"
STATE_CHECK_RENAMED_KEY: Final = "check_renamed"
STATE_CREATE_IF_MISSING_KEY: Final = "create_if_missing"
STATE_REMOVE_EMPTY_FOLDERS_KEY: Final = "remove_empty_folders"
STATE_ALGORITHM_KEY: Final = "algorithm"
STATE_EXCLUDED_PATTERNS_KEY: Final = "excluded_patterns"
STATE_BUCKETED_KEY: Final = "bucketed"
STATE_CHAINS_KEY: Final = "bucket_chains"
STATE_ORIGIN_KEY: Final = "origin"
STATE_LEFTOVER_KEY: Final = "leftover"
"""The keys this job writes itself down under; read back by it and by nothing else.

The source is its root's id and the path under it, or with no root the absolute path; the destination is always a root
and a path under it. The settings are captured, so a restored job is the job that was queued. Where the record was once
it left, and what of the original its cleanup could not remove, are absolute paths, as the cleanup's are (#712)."""


def saved_root_id(value: Any, what: str) -> UUID | None:
    """A root's id as a saved move holds it.

    :param value: the saved value.
    :param what: which root it is, for the error.
    :returns: the id, or ``None`` when none was saved.
    :raises ValueError: something other than an id was saved.
    """
    if value is None:
        return None
    try:
        return UUID(str(value))
    except ValueError as error:
        raise ValueError(f"A saved move's {what} is not an id: {value!r}") from error
