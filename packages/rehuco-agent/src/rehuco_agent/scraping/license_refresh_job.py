"""*Refresh License* as a job on the task queue ([[assets#licenses]], #688, #705, #724): it reads each license's text at
the store once, and checks every selected record's against it.

**The text a record keeps is the one first read, and a refresh never replaces it** (#724). A license with no text --
none kept, or one that is only whitespace (#725) -- gets the store's, with the hash of the store's text as its
original's. One with a text is checked: its entry's ``changed_upstream`` is set when the store's text hashes otherwise
than the original, and cleared when it matches again.
An entry with no hash -- an edited text, or one kept before the hash was -- is checked by its text: one that reads as
the store's takes the store's hash, unflagged, and one that does not is flagged, with none
(:meth:`~rehuco_core.AssetLicense.checked`). A text with no ``url`` is terms written for that item alone: it is left
as it is unless it reads as the store's at its license's ``url``, which makes it the store's, kept with its address and
hash (#725). Replacing an old text is the License Update's
(:mod:`~.license_update_job`), on the user's word.

**A record is written once, and only when something changed**: its texts and its entries are saved together, against the
version read, under its lock and inside the rename barrier (:meth:`~rehuco_core.Records.save`), then read into the open
catalog's cache, so what the License Update finds there is current once the job ends. What no reader knows,
what cannot be read, and what is locked, on a share that does not answer or written meanwhile is counted and logged, and
never stops the rest.
"""

import logging
from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Final, override

from borco_core import Presence, presence_of
from rehuco_core import (
    ASSET_PLUGIN,
    DEFAULT_RENAME_COORDINATOR,
    PROGRESS_UNIT_RESOURCES,
    AssetLicense,
    Catalog,
    JobControl,
    JobOutcome,
    LicenseTerms,
    LicenseTermsSet,
    RecordConflict,
    RecordLockedError,
    Records,
    RecordVersion,
    RehuDocument,
    RehuFormatError,
    RenameCoordinator,
    ResourceKey,
    TaskJobBase,
    record_version,
)
from rehuco_core.scraping.library_site import StoreLicenseText, StoreOfflineError
from rehuco_core.scraping.protocols import FetchError

LOG: Final = logging.getLogger(__name__)

type LicenseTextReader = Callable[[str], StoreLicenseText | None]
"""What reads the text a license's ``url`` names, today: the terms with the hash of the store's text, or ``None`` for an
address it knows no text for. It raises :class:`~.library_site.StoreOfflineError` for a store that does not answer and
:class:`~.protocols.FetchError` for an answer that is no text."""


class LicenseRefreshResult(Enum):
    """What became of one license of a record in a refresh or an update -- or of the whole record, when it was left out
    before its licenses were settled -- in the order a summary says them."""

    WRITTEN = "written"
    UPDATED = "updated"
    DIFFERENT = "changed at the store"
    UNCHANGED = "unchanged"
    MATCHED = "matching the store's text"
    EDITED = "edited, unlike the store's"
    OWN = "with terms of their own"
    NO_TEXT = "with no text to read"
    NOT_ASSET = "not assets"
    UNREADABLE = "unreadable"
    UNANSWERED = "whose text could not be read"
    LOCKED = "locked"
    OFFLINE = "offline"
    GONE = "gone"
    CHANGED = "changed meanwhile"


NEEDS_A_LOOK: Final = frozenset(
    {
        LicenseRefreshResult.DIFFERENT,
        LicenseRefreshResult.EDITED,
        LicenseRefreshResult.UNREADABLE,
        LicenseRefreshResult.UNANSWERED,
        LicenseRefreshResult.LOCKED,
        LicenseRefreshResult.OFFLINE,
        LicenseRefreshResult.GONE,
        LicenseRefreshResult.CHANGED,
    }
)
"""The results a user has something to do about: a text unlike the store's, or a record left as it was for a reason
that may pass."""

FLAGGED: Final = frozenset({LicenseRefreshResult.DIFFERENT, LicenseRefreshResult.EDITED})
"""The results that leave a license flagged: a text the License Update offers to replace with the store's."""


@dataclass
class RecordSettlement:
    """What settling one record's licenses decided, kept apart until its save lands: a record that cannot be written
    counts as why, never as what it would have become.

    :param results: each license's result.
    :param changed: whether its texts or its entries changed, so it is written.
    """

    results: list[LicenseRefreshResult] = field(default_factory=list)
    changed: bool = False


@dataclass(frozen=True)
class RecordLicenses:
    """What a check asks of the store for one record: each license's address, by the license's id.

    :param record: the ``.rehu``.
    :param urls: the address of each license to check, by its id.
    """

    record: Path
    urls: dict[str, str]


class LicenseRecords:
    """What the license jobs and the library scan do to a record's licenses: read it with its texts, settle each
    license against the store's text, and write it once, only when something changed (#725).

    :param username: whose identity the records are read and locked under.
    :param coordinator: the rename barrier every read and write of a record's files is made inside.
    :param results: what is counted, by result: shared with whoever reports it, and updated in place.
    :param written: told of each record once it is written, to read it into the catalog's cache.
    """

    def __init__(
        self,
        username: str,
        coordinator: RenameCoordinator,
        results: Counter[LicenseRefreshResult],
        written: Callable[[Path], None],
    ) -> None:
        self.__username: Final = username
        self.__coordinator: Final = coordinator
        self.__results: Final = results
        self.__written: Final = written

    def open(self, record: Path) -> tuple[RehuDocument, RecordVersion] | None:
        """Read a record with its license texts, and the version a save of it is checked against.

        :param record: the ``.rehu``.
        :returns: the document and its version; ``None`` for a record left out, counted as why: gone, unreachable,
            unreadable, its license file unreadable, or locked against saving.
        """
        try:
            with self.__coordinator.holding():
                document, text = RehuDocument.load_with_text(record, username=self.__username, license_terms=True)
        except FileNotFoundError:
            self.__results[LicenseRefreshResult.GONE] += 1
            LOG.warning("%s is gone: its licenses were not checked.", record)
            return None
        except RehuFormatError as error:
            self.__results[LicenseRefreshResult.UNREADABLE] += 1
            LOG.warning("%s: %s", record, error)
            return None
        except OSError as error:
            self.unreachable(record, error)
            return None
        reason = document.license_unreadable or "; ".join(reason.message for reason in document.lock_reasons)
        if reason:
            self.__results[LicenseRefreshResult.UNREADABLE] += 1
            LOG.warning("%s: its licenses were left as they are: %s", record, reason)
            return None
        return document, record_version(document.data, text)

    def settle(
        self, record: Path, document: RehuDocument, version: RecordVersion, settlement: RecordSettlement
    ) -> bool:
        """Write a record whose licenses changed, then count what settling them decided -- or, for a record that could
        not be written, why.

        :param record: the ``.rehu``.
        :param document: the record, its licenses and texts settled.
        :param version: the version it was read at.
        :param settlement: what settling decided.
        :returns: whether the record is as settled: written, or needing no write.
        """
        if settlement.changed and not self.__save(record, document, version):
            return False
        self.__results.update(settlement.results)
        return True

    def unreachable(self, record: Path, error: OSError) -> None:
        """Count a record that could not be reached: its share does not answer, or it could not be read.

        :param record: the ``.rehu``.
        :param error: what failed.
        """
        offline = presence_of(record.parent) is Presence.OFFLINE
        self.__results[LicenseRefreshResult.OFFLINE if offline else LicenseRefreshResult.UNREADABLE] += 1
        LOG.warning("%s: its licenses could not be %s: %s", record, "reached" if offline else "read", error)

    @staticmethod
    def entry(document: RehuDocument, license_id: str) -> AssetLicense | None:
        """One of a record's licenses.

        :param document: the record.
        :param license_id: the license's id.
        :returns: its entry; ``None`` when the record holds no such license.
        """
        return next((entry for entry in document.licenses if entry.license == license_id), None)

    @staticmethod
    def put(document: RehuDocument, entry: AssetLicense, read: StoreLicenseText | None = None) -> None:
        """Put a license's entry in its place, and the store's text under its id when one is given.

        :param document: the record.
        :param entry: the entry, by its id.
        :param read: the store's text to keep for it, or ``None`` to leave its text as it is.
        """
        document.licenses = [entry if held.license == entry.license else held for held in document.licenses]
        if read is not None:
            document.license_terms = (document.license_terms or LicenseTermsSet()).with_terms(entry.license, read.terms)

    def check(self, found: RecordLicenses, texts: dict[str, StoreLicenseText | None]) -> bool:
        """Settle one record's licenses against the store's texts, read again so what changed meanwhile is seen.

        :param found: the record, and the address of each license to check.
        :param texts: the store's text at each address; ``None`` for one already counted as unread.
        :returns: whether the record holds a text unlike the store's once it is settled, the License Update's to offer.
        """
        wanted = {license_id: read for license_id, url in found.urls.items() if (read := texts[url]) is not None}
        if not wanted:
            return False
        opened = self.open(found.record)
        if opened is None:
            return False
        document, version = opened
        settlement = RecordSettlement()
        for license_id, read in wanted.items():
            settlement.results.append(self.__check_license(found, document, license_id, read, settlement))
        settled = self.settle(found.record, document, version, settlement)
        return settled and not FLAGGED.isdisjoint(settlement.results)

    def __check_license(
        self,
        found: RecordLicenses,
        document: RehuDocument,
        license_id: str,
        read: StoreLicenseText,
        settlement: RecordSettlement,
    ) -> LicenseRefreshResult:
        """Settle one license of a record against the store's text.

        :param found: the record, and the address each license had when it was inspected.
        :param document: the record, read again; changed here.
        :param license_id: the license.
        :param read: the store's text at its address.
        :param settlement: marked changed when the license's entry or text is.
        :returns: what became of it.
        """
        entry = self.entry(document, license_id)
        if entry is None or (entry.url or "").strip() != found.urls[license_id]:
            LOG.info("%s: its license %s changed meanwhile; left as it is.", found.record, license_id)
            return LicenseRefreshResult.CHANGED
        # a text emptied, or of whitespace alone, is no text: it takes the store's
        held = (document.license_terms or LicenseTermsSet()).stated(license_id)
        if held is None:
            self.put(document, entry.with_original(read.source_hash), read)
            settlement.changed = True
            LOG.info("%s: the store's text of %s was written.", found.record, license_id)
            return LicenseRefreshResult.WRITTEN
        if held.url is None:
            return self.__own(found.record, document, entry, held=held, read=read, settlement=settlement)
        checked = entry.checked(read.source_hash, held.text, read.terms.text)
        if checked != entry:
            self.put(document, checked)
            settlement.changed = True
        if entry.original_hash is None:
            return LicenseRecords.__by_text(found.record, license_id, checked)
        if checked.changed_upstream:
            LOG.info(
                "%s: the store's text of %s changed since it was read (%s).",
                found.record,
                license_id,
                held.read.isoformat(),
            )
            return LicenseRefreshResult.DIFFERENT
        return LicenseRefreshResult.UNCHANGED

    def __own(  # pylint: disable=too-many-arguments  # one license, and what settling it needs
        self,
        record: Path,
        document: RehuDocument,
        entry: AssetLicense,
        *,
        held: LicenseTerms,
        read: StoreLicenseText,
        settlement: RecordSettlement,
    ) -> LicenseRefreshResult:
        """Settle a license whose text was typed for the item (no ``url``): one that reads as the store's is the
        store's, and is kept as read from it -- its address, its hash -- a license like any other from then on (#725);
        any other is the item's own, and is left as it is.

        :param record: the record, for the log.
        :param document: the record; changed here when the text is adopted.
        :param entry: the license's entry.
        :param held: the text the record keeps.
        :param read: the store's text at the entry's address.
        :param settlement: marked changed when the text is adopted.
        :returns: :attr:`~LicenseRefreshResult.MATCHED` or :attr:`~LicenseRefreshResult.OWN`.
        """
        if not AssetLicense.reads_as(held.text, read.terms.text):
            return LicenseRefreshResult.OWN
        self.put(document, entry.with_original(read.source_hash), read)
        settlement.changed = True
        LOG.info("%s: its typed text of %s reads as the store's, and is kept as the store's.", record, entry.license)
        return LicenseRefreshResult.MATCHED

    @staticmethod
    def __by_text(record: Path, license_id: str, checked: AssetLicense) -> LicenseRefreshResult:
        """What checking a license that held no hash by its text made of it.

        :param record: the record, for the log.
        :param license_id: the license.
        :param checked: its entry once checked (:meth:`~rehuco_core.AssetLicense.checked`): holding the store's hash
            when its text reads as the store's, flagged otherwise.
        :returns: :attr:`~LicenseRefreshResult.MATCHED` or :attr:`~LicenseRefreshResult.EDITED`.
        """
        if checked.original_hash is not None:
            return LicenseRefreshResult.MATCHED
        LOG.info("%s: its text of %s differs from the store's.", record, license_id)
        return LicenseRefreshResult.EDITED

    def __save(self, record: Path, document: RehuDocument, version: RecordVersion) -> bool:
        """Write a record against the version it was read at, under its lock and inside the rename barrier.

        :param record: the ``.rehu``.
        :param document: what to write.
        :param version: the version it was read at.
        :returns: whether it was written; one that was not is counted as why.
        """
        try:
            with self.__coordinator.holding():
                # a save never recreates a record that went from under it
                if not record.is_file():
                    self.__results[LicenseRefreshResult.GONE] += 1
                    LOG.warning("%s is gone: its licenses were not written.", record)
                    return False
                Records(self.__coordinator).save(
                    ResourceKey(record), document, version, username=self.__username, overwrite=False
                )
        except RecordConflict:
            self.__results[LicenseRefreshResult.CHANGED] += 1
            LOG.info("%s changed meanwhile; its licenses were left as they are.", record)
            return False
        except RecordLockedError as error:
            self.__results[LicenseRefreshResult.LOCKED] += 1
            LOG.warning("%s: its licenses were not written: %s", record, error)
            return False
        except OSError as error:
            self.unreachable(record, error)
            return False
        self.__written(record)
        return True


class LicenseRecordsJobBase(TaskJobBase):  # pylint: disable=abstract-method  # a base; each subclass runs
    """What a refresh and an update share: the records they read and write, who they write as, what they counted.

    **Unchained and not kept in the saved queue**: each reads a store, so it takes turns with no disk, and one cut off
    by a quit is asked for again, which costs nothing it did not already do.

    **Each record written is read into the catalog's cache at once** (:meth:`~rehuco_core.Catalog.reread`), as a scan
    reads the records it writes, and its row is kept for the browsers (:attr:`touched_rows`).

    :param username: whose identity the records are read and locked under.
    :param coordinator: the rename barrier every read and write of a record's files is made inside.
    :param catalog: the open catalog, whose cache each record written is read into; ``None`` for none.
    """

    chain = None
    progress_unit = PROGRESS_UNIT_RESOURCES

    def __init__(self, username: str, coordinator: RenameCoordinator, catalog: Catalog | None) -> None:
        super().__init__()
        self.__catalog: Final = catalog
        self._results = Counter[LicenseRefreshResult]()
        self.__touched: set[int] = set()
        self._records: Final = LicenseRecords(username, coordinator, self._results, self.__reread)

    @property
    def results(self) -> Counter[LicenseRefreshResult]:
        """How many licenses of records -- or whole records, for one left out -- each result happened to in the last
        run."""
        return self._results

    @property
    def touched_rows(self) -> set[int]:
        """The ids of the cache rows of the records written so far, for the browsers to read again once it ends."""
        return self.__touched

    @property
    def outcome(self) -> JobOutcome | None:
        """What the last run did, in one line: ``None`` before it counted anything.

        :returns: the line, every result that happened in the order of :class:`LicenseRefreshResult`.
        """
        parts = [f"{self._results[result]} {result.value}" for result in LicenseRefreshResult if self._results[result]]
        if not parts:
            return None
        return JobOutcome(", ".join(parts), clean=not any(self._results[result] for result in NEEDS_A_LOOK))

    @override
    def reset(self) -> None:
        """Forget what the last run counted."""
        super().reset()
        self._results.clear()
        self.__touched = set()

    def __reread(self, record: Path) -> None:
        """Read a record just written into the catalog's cache, and keep its row.

        :param record: the ``.rehu``.
        """
        if self.__catalog is not None:
            self.__touched |= self.__catalog.reread([record])


class RefreshLicenseJob(LicenseRecordsJobBase):
    """Read the texts the selected records' licenses name, write those a record has none of, and check the rest.

    :param records: the ``.rehu`` of each selected record.
    :param read_text: what reads the text a license's ``url`` names.
    :param username: whose identity the records are read and locked under.
    :param coordinator: the rename barrier the records' files are read and written inside.
    :param catalog: the open catalog, whose cache each record written is read into; ``None`` for none.
    """

    def __init__(
        self,
        records: Sequence[Path],
        read_text: LicenseTextReader,
        *,
        username: str,
        coordinator: RenameCoordinator = DEFAULT_RENAME_COORDINATOR,
        catalog: Catalog | None = None,
    ) -> None:
        super().__init__(username, coordinator, catalog)
        self.__records: Final = tuple(dict.fromkeys(records))
        self.__read_text: Final = read_text
        self.__changed: tuple[Path, ...] = ()
        self.label = f"Refresh License - {len(self.__records):,} record{'' if len(self.__records) == 1 else 's'}"

    @property
    def changed_records(self) -> tuple[Path, ...]:
        """The records holding a license whose store text changed since they read it, as the last run left them, in
        the order they were selected."""
        return self.__changed

    @override
    def reset(self) -> None:
        """Forget what the last run found."""
        super().reset()
        self.__changed = ()

    @override
    def run(self, control: JobControl) -> None:
        """Read the records, then each distinct license address once, then settle each record against it.

        :param control: the engine's face to this job.
        """
        self._results.clear()
        self.__changed = ()
        total = len(self.__records)
        wanted: list[RecordLicenses] = []
        for done, record in enumerate(self.__records, start=1):
            self.checkpoint()
            found = self.__inspect(record)
            if found is not None:
                wanted.append(found)
            control.report(done, total)
        urls = list(dict.fromkeys(url for found in wanted for url in found.urls.values()))
        done, total = total, total + len(urls) + len(wanted)
        texts: dict[str, StoreLicenseText | None] = {}
        for url in urls:
            self.checkpoint()
            texts[url] = self.__fresh(url, sum(list(found.urls.values()).count(url) for found in wanted))
            done += 1
            control.report(done, total)
        changed: list[Path] = []
        for found in wanted:
            self.checkpoint()
            if self._records.check(found, texts):
                changed.append(found.record)
            done += 1
            control.report(done, total)
        self.__changed = tuple(changed)

    def __inspect(self, record: Path) -> RecordLicenses | None:
        """What a record needs of the store: the address of each license it holds a store's text of, or none of.

        :param record: the ``.rehu``.
        :returns: the licenses to check; ``None`` when there are none, a license or a record left out counted as why:
            not an asset, stating no address, or unreadable.
        """
        opened = self._records.open(record)
        if opened is None:
            return None
        document, _ = opened
        if document.type != ASSET_PLUGIN.key:
            self._results[LicenseRefreshResult.NOT_ASSET] += 1
            return None
        if not document.licenses:
            self._results[LicenseRefreshResult.NO_TEXT] += 1
            return None
        urls: dict[str, str] = {}
        for entry in document.licenses:
            url = (entry.url or "").strip()
            if not url:
                self._results[LicenseRefreshResult.NO_TEXT] += 1
            else:
                urls[entry.license] = url
        return RecordLicenses(record, urls) if urls else None

    def __fresh(self, url: str, licenses: int) -> StoreLicenseText | None:
        """The text a license address gives today.

        :param url: the address.
        :param licenses: how many licenses of records state it, for what it counts when there is no text.
        :returns: the text; ``None`` when there is none to check against, counted as why: a store that does not
            answer costs the licenses of that address and no other, and the refresh is asked for again.
        """
        try:
            read = self.__read_text(url)
        except (StoreOfflineError, FetchError) as error:
            self._results[LicenseRefreshResult.UNANSWERED] += licenses
            LOG.warning("The license text of %s could not be read: %s", url, error)
            return None
        if read is None:
            self._results[LicenseRefreshResult.NO_TEXT] += licenses
            LOG.info("No text is known for the license address %s: %s license(s) left as they are.", url, licenses)
        return read
