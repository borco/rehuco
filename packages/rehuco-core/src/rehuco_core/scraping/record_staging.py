"""A new record written whole, never half of one ([[acquisition-tooling#library-scan-job]], #682, #762).

The screenshots, the license texts and, last, the ``.rehu`` are written into a staging folder beside the record's
place, its name starting with a dot so a bucket listing does not count it, and renamed into place in one step once all
of it is there. Until that last write the folder holds no record a catalog scan could read; a failure, or a stop raised
from the caller's checkpoint, removes it. Both a library scan's records and a scraped one are written by this rule.
"""

import logging
import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Final

from requests import RequestException

from .. import (
    INFO_REHU_FILENAME,
    LicenseTermsSet,
    Records,
    RehuDocument,
    ResourceKey,
    locked_record,
    save_screenshot,
    write_license_terms,
)
from .image_pipeline import NotAnImageError, acquire
from .results import ScrapedImage

LOG: Final = logging.getLogger(__name__)


def stage_record(  # pylint: disable=too-many-arguments
    staging: Path,
    document: RehuDocument,
    images: tuple[ScrapedImage, ...],
    terms: LicenseTermsSet,
    *,
    username: str,
    page_url: str,
    checkpoint: Callable[[], None],
) -> None:
    """Write the record's screenshots, its license texts and, last, the record itself into the staging folder.

    The ``.rehu`` goes last, so until the very end the folder holds nothing a catalog scan reads as a record. A
    screenshot that cannot be fetched is left out, with a warning: one image lost, never the record.

    :param staging: the folder, removed first if a crash left it.
    :param document: the record, its fields written.
    :param images: its screenshots, to fetch.
    :param terms: its licenses' texts, by id; none written when empty.
    :param username: who the record is written as.
    :param page_url: the page the record was read from, which a screenshot left out is logged against.
    :param checkpoint: called before each screenshot, where the work may stop by raising.
    :raises OSError: a write failed.
    """
    if staging.exists():
        shutil.rmtree(staging)
    staging.mkdir(parents=True)
    rehu = staging / INFO_REHU_FILENAME
    for image in images:
        checkpoint()
        try:
            fetched = acquire(image.url, image.referrer)
            save_screenshot(staging, rehu.stem, fetched.data, fetched.extension, image.slot)
        except (RequestException, NotAnImageError, ValueError) as error:
            # a slot past the numbered set's end is a ValueError: one image lost, never the record
            LOG.warning("A screenshot of %s was left out: %s (%s)", page_url, image.url, error)
    if terms.terms:
        with locked_record(rehu, user=username):
            write_license_terms(rehu, terms)
    Records().save(ResourceKey(rehu), document, None, username=username, overwrite=False, new=True)


def write_record_whole(  # pylint: disable=too-many-arguments
    final: Path,
    staging: Path,
    document: RehuDocument,
    images: tuple[ScrapedImage, ...],
    terms: LicenseTermsSet,
    *,
    username: str,
    page_url: str,
    checkpoint: Callable[[], None],
) -> None:
    """Stage the record (:func:`stage_record`) and rename the staging folder to its place in one step.

    :param final: the record's folder, not there yet.
    :param staging: the folder to stage in, beside ``final``, its name starting with a dot.
    :param document: the record, its fields written.
    :param images: its screenshots, to fetch.
    :param terms: its licenses' texts, by id.
    :param username: who the record is written as.
    :param page_url: the page the record was read from.
    :param checkpoint: called where the work may stop by raising.
    :raises OSError: a write or the rename failed; the staging folder is removed, as it is whatever ends the write
        before the rename.
    """
    placed_whole = False
    try:
        stage_record(staging, document, images, terms, username=username, page_url=page_url, checkpoint=checkpoint)
        staging.rename(final)
        placed_whole = True
    finally:
        # a pause, a cancel or a failure leaves nothing a catalog scan could take for a record
        if not placed_whole:
            shutil.rmtree(staging, ignore_errors=True)
