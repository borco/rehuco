"""Mapping the roots of a catalog this machine can find without being asked (#514)."""

import logging
from typing import Final

from rehuco_core import RehucoFile, RootMappings, resolve_location

LOG: Final = logging.getLogger(__name__)


def map_known_roots(file: RehucoFile, mappings: RootMappings) -> None:
    """Map the roots of ``file`` this machine can find without being asked -- a share it has mounted, a folder on its
    own disks -- except those the user chose to skip.

    :param file: the catalog.
    :param mappings: this machine's mappings, saved when this added to them.
    """
    found = False
    for root in mappings.unmapped(file):
        folder = None if mappings.skipped(root.root_id) else resolve_location(root.location)
        if folder is not None:
            mappings.map(root.root_id, folder)
            found = True
    if found:
        try:
            mappings.save()
        except OSError as error:
            LOG.error("Could not save the root mappings: %s", error)
