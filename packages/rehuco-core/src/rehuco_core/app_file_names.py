"""Which file names are the app's own, whatever folder they are in ([[nodes#web-pages]], #433).

:mod:`rehuco_core.rehu_file_kinds` says what a file is *to a record*, which takes its folder's listing. This is the
half a name alone answers: a record, what the app keeps beside one, and the catalog's own files. A screenshot is not
among them, being an image anyone may look at, nor is an external checker's ``.md5`` or ``.sfv``, bookkeeping only
beside a record of the same stem.
"""

from typing import Final

from .bookmarks.bookmarks_file import BOOKMARKS_SUFFIX
from .constants import (
    CHECKSUM_RECORD_SUFFIX,
    LICENSE_SIDECAR_SUFFIX,
    REHUCO_SUFFIX,
    REHUDB_SUFFIX,
    SCAN_JOURNAL_SUFFIX,
    SCAN_SIDECAR_SUFFIX,
    USER_SIDECAR_SUFFIX,
)
from .record_file_lock import is_lock_name
from .rehumove_file import REHUMOVE_SUFFIX
from .rehuroot_file import REHUROOT_SUFFIX
from .resource_scoping import is_record_name
from .tc_conversion_backups import is_conversion_backup

APP_FILE_SUFFIXES: Final = (
    USER_SIDECAR_SUFFIX,
    LICENSE_SIDECAR_SUFFIX,
    CHECKSUM_RECORD_SUFFIX,
    SCAN_SIDECAR_SUFFIX,
    SCAN_JOURNAL_SUFFIX,
    REHUMOVE_SUFFIX,
    REHUCO_SUFFIX,
    REHUROOT_SUFFIX,
    REHUDB_SUFFIX,
    BOOKMARKS_SUFFIX,
)
"""What the names of the app's own files end with, the records, locks and backups aside."""


def is_app_file_name(filename: str) -> bool:
    """Whether a file is a record, a sidecar, a lock or another file of the app's own, by its name alone.

    :param filename: a file's name, not its path, as the disk spells it.
    :returns: whether it is one.
    """
    return (
        is_record_name(filename)
        or filename.lower().endswith(APP_FILE_SUFFIXES)
        or is_lock_name(filename)
        or is_conversion_backup(filename)
    )
