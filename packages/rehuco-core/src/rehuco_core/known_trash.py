"""What is nobody's content, whatever a machine's settings say ([[reference-images#scan-sidecar]], #804).

A scan takes what this machine's settings hide too, since what it writes is everyone's. What it leaves out is trash on
every machine: the files the systems leave behind, and all there is in the folders they and a NAS keep for themselves.
An archive packed on such a machine brings them along.
"""

import fnmatch
from pathlib import PurePosixPath
from typing import Final

from .constants import EXCLUDED_FILE_PATTERNS

TRASH_FOLDERS: Final = (
    "__macosx",
    ".trash",
    ".trashes",
    ".trash-*",
    "$recycle.bin",
    "recycler",
    "@recycle",
    "#recycle",
    ".@__thumb",
    "@eadir",
)
"""The folders, as lower-case globs: macOS's archive metadata, the trash of macOS, Linux, Windows, QNAP and Synology,
and the thumbnails QNAP and Synology make."""

TRASH_FILES: Final = tuple(pattern.lower() for pattern in EXCLUDED_FILE_PATTERNS)
"""The files, as lower-case globs: what the exclusions start as, whatever a machine has made of them since."""


def is_known_trash(name: str) -> bool:
    """Whether a file is trash on every machine.

    :param name: its path inside its archive or resource, with ``/`` between the folders.
    :returns: whether its own name, or a folder it is in, is one of those above, whatever the case.
    """
    *folders, file = PurePosixPath(name.lower()).parts or ("",)
    return any(fnmatch.fnmatchcase(file, pattern) for pattern in TRASH_FILES) or any(
        fnmatch.fnmatchcase(folder, pattern) for folder in folders for pattern in TRASH_FOLDERS
    )
