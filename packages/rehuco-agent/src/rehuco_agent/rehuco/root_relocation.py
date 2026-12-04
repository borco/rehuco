"""Where a root may be pointed: the checks a root's location change makes before anything is written (#717)."""

from collections.abc import Sequence
from pathlib import Path

from rehuco_core import MappedRoot, RehucoFile, RehucoRoot, RootOverlap, location_of


class RootRelocation:  # pylint: disable=too-few-public-methods  # the rules live in the class they serve
    """The rules for pointing a root at another folder, pure -- no disk is touched but the mount tables
    :func:`~rehuco_core.location_of` reads."""

    @staticmethod
    def location_for(file: RehucoFile, root: RehucoRoot, folder: Path, mapped: Sequence[MappedRoot]) -> str:
        """The location a root has once it is at ``folder``, if it may be there.

        :param file: the open catalog.
        :param root: the root.
        :param folder: where it would be, on this machine.
        :param mapped: the catalog's roots this machine reaches, the root itself among them.
        :returns: the location, as :func:`~rehuco_core.location_of` spells it.
        :raises ValueError: the folder cannot be named as a location, overlaps another root, or holds a root file of
            this catalog, which never lives inside a root; the message says which.
        """
        location = location_of(folder)
        moved = MappedRoot(root.root_id, root.label, location, folder)
        others = tuple(other for other in mapped if other.root_id != root.root_id)
        found = (
            RootOverlap.find(folder, others),
            *(RootOverlap.find(held.file, [moved]) for held in file.roots if held.file is not None),
        )
        refusal = next((overlap for overlap in found if overlap is not None), None)
        if refusal is not None:
            raise ValueError(refusal.message)
        return location
