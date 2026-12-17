"""Whether a record is a copy in transit: opened from inside a root's temporary folder (#739,
[[mounts-and-storage#staged-move]])."""

from collections.abc import Iterable
from pathlib import Path

from rehuco_core import MappedRoot, is_in_temporary_folder, location_of, path_key


def is_in_transit(path: Path, roots: Iterable[MappedRoot]) -> bool:
    """Whether ``path`` is at or beneath the temporary folder of one of ``roots``: a move's staged copy, about to be put
    in place or removed.

    By spelling first. A share is reached by a letter and by its UNC path, so a path that names the folder anywhere is
    compared by location too, which asks this machine's drive or mount table and never the share.

    :param path: the record, by its absolute path.
    :param roots: the open catalog's roots this machine reaches.
    :returns: whether it is.
    """
    names = {path_key(part) for part in path.parts}
    for root in roots:
        if path_key(root.temporary_folder) not in names:
            continue
        if is_in_temporary_folder(path, root.path, root.temporary_folder):
            return True
        there, here = Path(location_of(path)), Path(location_of(root.path))
        if is_in_temporary_folder(there, here, root.temporary_folder):
            return True
    return False
