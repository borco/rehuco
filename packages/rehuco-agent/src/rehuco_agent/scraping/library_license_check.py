"""The last pass of a library scan: the license texts of the records the root already holds ([[assets#licenses]],
[[acquisition-tooling#library-scan-job]], #725).

A scan skips every record its root holds, so a change of the store's terms would be seen only on a record dropped or
refreshed again. This pass reads each distinct license address **once** -- the scan's own reader, so a text the walk
read is not read again -- and asks the catalog's cache which records must be written: **the cache names them, no
record is opened to find out** (:meth:`~rehuco_core.CatalogCache.due_license_checks`). Only those are checked and
written, each under its lock, by the rules *Refresh License* applies (:class:`~.license_refresh_job.LicenseRecords`):
a quiet run writes nothing, and a change of the store's terms writes each record holding them once.

A store that does not answer, or answers no text, ends the pass as it ends the walk
(:class:`~.library_site.StoreOfflineError`, :class:`~.protocols.FetchError`): the scan waits or pauses, and the next
run asks the cache again.
"""

import logging
from collections.abc import Callable
from pathlib import Path
from typing import Final
from uuid import UUID

from rehuco_core import CatalogCache
from rehuco_core.scraping.library_site import StoreLicenseText

from .license_refresh_job import LicenseRecords, RecordLicenses

LOG: Final = logging.getLogger(__name__)

type LicenseUrlReader = Callable[[str], StoreLicenseText | None]
"""What reads the text a license's ``url`` names, once per run: ``None`` for an address the store knows no text for."""


def check_library_licenses(  # pylint: disable=too-many-arguments  # what one pass of a scan holds open
    cache: CatalogCache,
    root_id: UUID,
    root_folder: Path,
    *,
    records: LicenseRecords,
    read_text: LicenseUrlReader,
    checkpoint: Callable[[], None],
) -> None:
    """Read each license address the root's records state, then check the records the cache names, writing only those.

    :param cache: the catalog's cache.
    :param root_id: the scanned root.
    :param root_folder: the root's folder on this machine.
    :param records: what checks and writes a record's licenses.
    :param read_text: what reads the text a license's ``url`` names.
    :param checkpoint: called between two reads and two records, where the scan may be stopped.
    :raises StoreOfflineError: the store, or a page holding a text, does not answer.
    :raises FetchError: a text is not what it should be.
    """
    texts: dict[str, StoreLicenseText | None] = {}
    for url in cache.license_urls(root_id):
        checkpoint()
        texts[url] = read_text(url)
        if texts[url] is None:
            LOG.info("No text is known for the license address %s: its records are left as they are.", url)
    hashes = {url: read.source_hash for url, read in texts.items() if read is not None}
    for path, urls in cache.due_license_checks(root_id, hashes).items():
        checkpoint()
        records.check(RecordLicenses(root_folder.joinpath(*path.split("/")), urls), texts)
