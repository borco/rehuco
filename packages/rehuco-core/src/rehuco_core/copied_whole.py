"""The files one copy wrote, or read back, whole in this session, so a copy that goes on passes over them unread (#764,
[[appendices.task-queue#priority]]).

A copy stopped for a job of priority 0, or paused by hand, goes on in the same session. Each file it already had whole
is passed over while the original and the copy still have the size and date they had then; nothing else is read. This
is never written down: after a restart the copy is read back as before. Nothing is taken on trust either way, since the
check of the copy reads every file before the original is touched.
"""

import os
from pathlib import Path
from typing import Final

Signature = tuple[int, int]
"""What a file's listing says of it: its size and its modification time, in nanoseconds."""


def signature_of(path: Path) -> Signature:
    """What ``path``'s listing says of it now.

    :param path: the file.
    :returns: its size and modification time.
    :raises OSError: it could not be listed.
    """
    stat = os.stat(path)
    return stat.st_size, stat.st_mtime_ns


class CopiedWhole:
    """What one copy had whole in this session: by journal entry, the original's signature taken before its bytes were
    read, and the copy's once it was written or before it was read back."""

    def __init__(self) -> None:
        self.__seen: Final[dict[str, tuple[Signature, Signature]]] = {}

    def saw(self, entry: str, source: Signature, target: Signature) -> None:
        """Note a file the copy has whole.

        :param entry: the target file, as the journal spells it.
        :param source: the original's signature, taken before its bytes were read.
        :param target: the copy's, taken once it was written, or before it was read back.
        """
        self.__seen[entry] = (source, target)

    def holds(self, entry: str, source: Path, target: Path) -> bool:
        """Whether a file noted whole still is: the original and the copy have the size and date they had then. One that
        changed, or will not list, is forgotten.

        :param entry: the target file, as the journal spells it.
        :param source: the original, where it is now.
        :param target: the copy.
        :returns: whether the copy can be passed over unread.
        """
        seen = self.__seen.get(entry)
        if seen is None:
            return False
        try:
            same = (signature_of(source), signature_of(target)) == seen
        except OSError:
            same = False
        if not same:
            del self.__seen[entry]
        return same
