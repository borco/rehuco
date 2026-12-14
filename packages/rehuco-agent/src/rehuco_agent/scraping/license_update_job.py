"""The License Update as a job on the task queue ([[assets#licenses]], #724): the store's text of a license replaces the
old one in every record the user chose, on their word.

A record's text is only ever replaced here. Each license's store text is read once, and each record keeps it as its new
original -- the text, and the hash of the store's -- **only while it still holds the original the user was shown**,
flagged: one written meanwhile, checked again or updated already is left as it is and counted. The record is saved
against the version read, as a refresh saves it (:class:`~.license_refresh_job.LicenseRecordsJobBase`).
"""

import logging
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final, override

from rehuco_core import (
    DEFAULT_RENAME_COORDINATOR,
    AssetLicense,
    Catalog,
    JobControl,
    LicenseTerms,
    LicenseTermsSet,
    RenameCoordinator,
)
from rehuco_core.scraping.library_site import StoreLicenseText, StoreOfflineError
from rehuco_core.scraping.protocols import FetchError

from .license_refresh_job import (
    LicenseRecordsJobBase,
    LicenseRefreshResult,
    LicenseTextReader,
    RecordSettlement,
)

LOG: Final = logging.getLogger(__name__)


@dataclass(frozen=True)
class LicenseInstance:
    """The records holding one old text of a license, as the License Update dialog showed them.

    :param license: the license's short id.
    :param url: where the store states its terms.
    :param original_hash: the hash of the old text the records hold; ``None`` for edited texts.
    :param records: each record's ``.rehu``.
    :param text: for edited texts, which no hash tells apart: the text the records were shown holding, its whitespace
        collapsed; ``None`` when none could be read.
    """

    license: str
    url: str
    original_hash: str | None
    records: tuple[Path, ...]
    text: str | None = None


class UpdateLicenseJob(LicenseRecordsJobBase):
    """Replace the old texts the user chose with the store's, in each record still holding the one shown.

    :param instances: the old texts to replace, each with its records.
    :param read_text: what reads the text a license's ``url`` names.
    :param username: whose identity the records are read and locked under.
    :param coordinator: the rename barrier the records' files are read and written inside.
    :param catalog: the open catalog, whose cache each record written is read into; ``None`` for none.
    """

    def __init__(
        self,
        instances: Sequence[LicenseInstance],
        read_text: LicenseTextReader,
        *,
        username: str,
        coordinator: RenameCoordinator = DEFAULT_RENAME_COORDINATOR,
        catalog: Catalog | None = None,
    ) -> None:
        super().__init__(username, coordinator, catalog)
        self.__instances: Final = tuple(instances)
        self.__read_text: Final = read_text
        count = sum(len(instance.records) for instance in self.__instances)
        self.label = f"Update License - {count:,} record{'' if count == 1 else 's'}"

    @override
    def run(self, control: JobControl) -> None:
        """Read each license address once, then replace each chosen record's old text with the store's.

        :param control: the engine's face to this job.
        """
        self._results.clear()
        total = sum(len(instance.records) for instance in self.__instances)
        done = 0
        texts: dict[str, StoreLicenseText | None] = {}
        for instance in self.__instances:
            if instance.url not in texts:
                self.checkpoint()
                texts[instance.url] = self.__fresh(instance)
            read = texts[instance.url]
            for record in instance.records:
                self.checkpoint()
                if read is None:
                    self._results[LicenseRefreshResult.UNANSWERED] += 1
                else:
                    self.__update(record, instance, read)
                done += 1
                control.report(done, total)

    def __fresh(self, instance: LicenseInstance) -> StoreLicenseText | None:
        """The text a license's address gives today.

        :param instance: the old text whose license is read.
        :returns: the text; ``None`` when it cannot be read, or no text is known there -- logged.
        """
        try:
            read = self.__read_text(instance.url)
        except (StoreOfflineError, FetchError) as error:
            LOG.warning("The license text of %s could not be read: %s", instance.url, error)
            return None
        if read is None:
            LOG.warning("No text is known for the license address %s.", instance.url)
        return read

    @staticmethod
    def __shown(entry: AssetLicense, held: LicenseTerms, instance: LicenseInstance) -> bool:
        """Whether a record's license is still the one the user was shown: its address, its original, flagged -- and,
        for an edited text, which holds no hash, its text, since one edited again and flagged again by a refresh
        meanwhile is another text.

        :param entry: the entry as the record holds it now.
        :param held: the text the record holds now.
        :param instance: the old text the record was shown holding.
        :returns: whether it is.
        """
        return (
            (entry.url or "").strip() == instance.url
            and entry.original_hash == instance.original_hash
            and entry.changed_upstream
            and (instance.original_hash is not None or " ".join(held.text.split()) == instance.text)
        )

    def __update(self, record: Path, instance: LicenseInstance, read: StoreLicenseText) -> None:
        """Replace one record's old text of a license with the store's, if it still holds the one shown, flagged.

        :param record: the ``.rehu``.
        :param instance: the old text the record was shown holding.
        :param read: the store's text.
        """
        opened = self._records.open(record)
        if opened is None:
            return
        document, version = opened
        entry = self._records.entry(document, instance.license)
        held = (document.license_terms or LicenseTermsSet()).get(instance.license)
        if entry is None or held is None or held.url is None or not UpdateLicenseJob.__shown(entry, held, instance):
            self._results[LicenseRefreshResult.CHANGED] += 1
            LOG.info("%s: its text of %s changed meanwhile; left as it is.", record, instance.license)
            return
        self._records.put(document, entry.with_original(read.source_hash), read)
        if self._records.settle(
            record, document, version, RecordSettlement([LicenseRefreshResult.UPDATED], changed=True)
        ):
            LOG.info("%s: its text of %s was updated to the store's.", record, instance.license)
